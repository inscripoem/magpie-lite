#!/usr/bin/env python3
"""Measure matched native Magpie binaries on a GitHub-hosted Windows runner."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from membership import coverage, summarize
from win32_probe import Windows, running_fixture


class Sampler:
    def __init__(self, job):
        self.start = time.monotonic()
        self.stage = "startup"
        self.samples = []
        self.failure = None
        self.complete = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, args=(job,), daemon=True)
        self.thread.start()

    def loop(self, job):
        try:
            while not self.stop.is_set():
                at, stage = time.monotonic(), self.stage
                processes = job.sample()
                spent = time.monotonic() - at
                self.samples.append({"at_ms": (at - self.start) * 1000, "elapsed_ms": spent * 1000,
                                     "stage": stage, "processes": processes})
                if not coverage(processes):
                    self.complete.set()
                self.stop.wait(max(0, .1 - spent))
        except Exception as error:
            self.failure = error
            self.complete.set()

    def check(self):
        if self.failure is not None:
            raise RuntimeError("Windows process discovery or memory sampling failed") from self.failure

    def wait_for_roles(self):
        if not self.complete.wait(25):
            last = self.samples[-1]["processes"] if self.samples else []
            raise RuntimeError("startup never measured required process roles: " + ", ".join(sorted(coverage(last))))
        self.check()

    def finish(self):
        self.stop.set()
        self.thread.join(5)
        if self.thread.is_alive():
            raise RuntimeError("Windows resource sampler did not stop in five seconds")
        self.check()


def run(bench, api, binary, bun, output, mode, concurrency, post_idle):
    output.mkdir()
    with ThreadingHTTPServer(("127.0.0.1", 0), bench.Vendor) as server:
        server.daemon_threads = True
        server.account_requests = {}
        server.account_lock = threading.Lock()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory(prefix="lite-win-bench-") as temp:
                root = Path(temp).resolve()
                e = bench.environment(root / "home")
                exe = root / "magpie.exe"
                shutil.copyfile(binary, exe)
                (root / ".portable").touch()
                data = root / "data"
                data.mkdir()
                profile = data / "webview2"
                e.update(CI="true", MAGPIE_NO_INSTALL="1", MAGPIE_NO_SHORTCUT="1", MAGPIE_DRAIN="0",
                         MAGPIE_BUN=str(bun), MAGPIE_ADDR=bench.free_address(), GOMAXPROCS="4")
                origin = f"http://127.0.0.1:{server.server_port}"
                e.update(FAKE_BASE=origin + "/v1", FAKE_API=origin + "/v1", HTTP_PROXY=origin,
                         HTTPS_PROXY=origin, NO_PROXY="127.0.0.1,localhost")
                (data / "settings.json").write_text(json.dumps({"lightweight": False}), encoding="utf-8")
                (data / "plugins.json").write_text(json.dumps({"plugins": [
                    {"spec": str(bench.FAKE_PLUGIN)}, {"spec": str(bench.SECOND_PLUGIN)}]}), encoding="utf-8")
                accounts = {"fakeco" + suffix: {"type": "api", "key": key}
                            for suffix, key in zip(("", "#second", "#third"), bench.FAKE_KEYS)}
                accounts["lite-fixture-alt"] = {"type": "api", "key": bench.ALT_KEY}
                (data / "plugin-auth.json").write_text(json.dumps(accounts), encoding="utf-8")
                args = [str(exe), "tray"] if mode == "tray" else [str(exe), "app", "providers"]
                start = time.monotonic()
                with (output / "app.log").open("wb") as log, running_fixture(api, args, e, root, log, profile, bun) as job:
                    def expire():
                        expired.set()
                        api.end_job(job.hjob, 1)

                    expired = threading.Event()
                    watchdog = threading.Timer(180, expire)
                    watchdog.daemon = True
                    watchdog.start()
                    sampler = Sampler(job)
                    try:
                        base = "http://" + e["MAGPIE_ADDR"]
                        models = bench.ready(job, base, ["fake-1", "lite-fixture-alt-1"])
                        sampler.wait_for_roles()
                        ready_ms = (time.monotonic() - start) * 1000
                        sampler.stage = "warmup"
                        for model in models:
                            bench.request(base, model)
                        with server.account_lock:
                            server.account_requests.clear()
                        sampler.stage = "idle"
                        time.sleep(2)
                        sampler.stage = "load"
                        barrier = threading.Barrier(concurrency)
                        with ThreadPoolExecutor(max_workers=concurrency) as pool:
                            queued = [pool.submit(bench.request, base, models[i % 2], barrier, .005)
                                      for i in range(concurrency)]
                            requests = [f.result() for f in queued]
                        sampler.stage = "post_load_idle"
                        if post_idle:
                            time.sleep(post_idle)
                        if expired.is_set():
                            raise RuntimeError("180 second fixture watchdog expired")
                        with server.account_lock:
                            counts = dict(server.account_requests)
                        if (counts.get(bench.ALT_KEY, 0) != concurrency // 2
                                or sum(counts.get(k, 0) for k in bench.FAKE_KEYS) != (concurrency + 1) // 2):
                            raise RuntimeError("did not verify all requests across both fixture plugins")
                    finally:
                        watchdog.cancel()
                        watchdog.join(5)
                        try:
                            sampler.finish()
                        finally:
                            with gzip.open(output / "samples.json.gz", "wt", encoding="utf-8") as raw:
                                json.dump(sampler.samples, raw, ensure_ascii=False)
                    stats = {"startup_to_plugins_and_webview_processes_ms": ready_ms,
                             "concurrency": concurrency, "stream_checks_passed": len(requests),
                             "synthetic_account_requests": counts, "requests": requests,
                             "idle": summarize(sampler.samples, "idle"), "load": summarize(sampler.samples, "load")}
                    if post_idle:
                        stats["post_load_idle"] = summarize(sampler.samples, "post_load_idle")
                    versions = {p["webview2_file_version"] for s in sampler.samples for p in s["processes"]
                                if p["role"] == "webview-browser"}
                    if len(versions) != 1:
                        raise RuntimeError(f"expected one observed WebView2 Runtime version, found {sorted(versions)}")
                    stats["webview2_file_version"] = versions.pop()
                    print(f"{output.name} verified {len(requests)} streams and process coverage; checking cleanup",
                          flush=True)
                return stats
        finally:
            server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path, help="Magpie checkout with build/lite/benchmark.py")
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--lite", required=True, type=Path)
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--comparison", choices=("pinned-upstream", "same-binary"), default="pinned-upstream")
    parser.add_argument("--mode", choices=("tray", "app"), default="tray")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--concurrency", type=int, nargs="+", default=(5, 30))
    parser.add_argument("--post-idle", type=int, default=10, help="seconds to sample following each load")
    args = parser.parse_args()
    if (sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        parser.error("requires a disposable GitHub-hosted Windows runner")
    if not 1 <= args.trials <= 5 or any(not 2 <= n <= 30 for n in args.concurrency) or not 0 <= args.post_idle <= 60:
        parser.error("provide 1–5 trials, 2–30 concurrent requests and post-idle 0–60 seconds")
    args.out.mkdir(parents=True, exist_ok=False)
    api = Windows()
    if not api.session_of(os.getpid()):
        parser.error("the runner is in Session 0; use an interactive desktop session")
    self_memory = api.stats(api.current())
    if not 0 < self_memory["private_working_set_bytes"] <= self_memory["working_set_bytes"]:
        parser.error("private working-set fields from PROCESS_MEMORY_COUNTERS_EX2 are unavailable")
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    bins = {"upstream": args.upstream.resolve(strict=True), "lite": args.lite.resolve(strict=True)}
    bun = args.bun.resolve(strict=True)
    report = {"complete": False, "platform": platform.platform(), "machine": platform.machine(),
              "comparison": args.comparison, "python": platform.python_version(),
              "mode": f"portable Windows native {args.mode}", "post_idle_seconds": args.post_idle,
              "utc_timestamp": datetime.now(timezone.utc).isoformat(),
              "primary_counter": "sum of private resident working set over the attributed fixture process group",
              "self_probe": self_memory,
              "bun_version": subprocess.check_output([str(bun), "--version"], text=True, timeout=15).strip(),
              "bun_sha256": bench.digest_file(bun),
              "binaries": {n: {"bytes": p.stat().st_size, "sha256": bench.digest_file(p)} for n, p in bins.items()},
              "fixture_sha256": {p.name: bench.digest_file(p) for p in (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)},
              "runs": []}
    if args.comparison == "same-binary" and report["binaries"]["upstream"] != report["binaries"]["lite"]:
        parser.error("same-binary smoke requires identical executable bytes")

    def save():
        scratch = args.out / "result.tmp"
        scratch.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        scratch.replace(args.out / "result.json")

    try:
        for n in args.concurrency:
            for trial in range(args.trials):
                for side in (tuple(bins) if trial % 2 == 0 else tuple(reversed(bins))):
                    name = f"{side}-{n}-{trial + 1}"
                    print(f"Measuring {name}", flush=True)
                    one = run(bench, api, bins[side], bun, args.out / name, args.mode, n, args.post_idle)
                    report["runs"].append({"variant": side, "trial": trial + 1, **one})
                    save()
                    idle, load = one["idle"], one["load"]
                    mib = 1024 ** 2
                    print(f"{name} WebView2={one['webview2_file_version']} streams={one['stream_checks_passed']} "
                          f"idle_samples={idle['samples']} load_samples={load['samples']} roles={','.join(load['by_role'])} "
                          f"idle_private_ws_mib={idle['median_private_working_set_bytes'] / mib:.2f} "
                          f"load_peak_private_ws_mib={load['peak_private_working_set_bytes'] / mib:.2f} "
                          f"load_peak_private_commit_mib={load['peak_private_commit_bytes'] / mib:.2f} "
                          f"load_peak_summed_ws_mib={load['peak_working_set_bytes'] / mib:.2f}", flush=True)
        runtimes = {r["webview2_file_version"] for r in report["runs"]}
        if len(runtimes) != 1:
            raise RuntimeError(f"the WebView2 Runtime changed between trials: {sorted(runtimes)}")
        report["webview2_file_version"] = runtimes.pop()
        report["complete"] = True
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        save()


if __name__ == "__main__":
    main()
