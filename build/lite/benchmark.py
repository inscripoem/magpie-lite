#!/usr/bin/env python3
"""Compare real gateway + Bun process trees against the same local vendor.

Linux /proc provides RSS, PSS and CPU time. By default this measures the
headless gateway. The native profiles also count the WebKit children.
Run alone on the machine after correctness tests, not beside those tests.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from native_fixture import window_ids
from sandbox import ROOT, environment

FAKE_PLUGIN = ROOT / "internal/plugin/testdata/fake/index.js"
SECOND_PLUGIN = Path(__file__).with_name("benchmark_provider.mjs")
ALT_KEY = "synthetic-alternate-key"
FAKE_KEYS = ("synthetic-key", "synthetic-key#second", "synthetic-key#third")
TEXT = "0123456789abcdef" * 256
EVENTS = 1024
MAIN_SETTLE_SECONDS = 5  # Beyond the panel's three-second prewarm.
FRAME = ("data: " + json.dumps({"id": "fixture", "object": "chat.completion.chunk",
    "model": "fake-1", "choices": [{"index": 0, "delta": {"content": TEXT},
    "finish_reason": None}]}, separators=(",", ":")) + "\n\n").encode()
DONE = b'data: {"id":"fixture","object":"chat.completion.chunk","model":"fake-1","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
EXPECTED_HASH = hashlib.sha256(TEXT.encode() * EVENTS).hexdigest()
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Vendor(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(503, "local fixture refuses external services")

    def do_CONNECT(self):
        self.send_error(503, "local fixture refuses external services")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.server.account_requests is not None:
            key = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if key not in (*FAKE_KEYS, ALT_KEY):
                self.send_error(403, "expected a synthetic plugin account")
                return
            with self.server.account_lock:
                self.server.account_requests[key] = self.server.account_requests.get(key, 0) + 1
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(FRAME) * EVENTS + len(DONE)))
        self.end_headers()
        try:
            for _ in range(EVENTS):
                self.wfile.write(FRAME)
                self.wfile.flush()
            self.wfile.write(DONE)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def digest_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def process_stat(pid):
    # comm may contain spaces and ')'; fields after its final ')' are stable.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return fields[0], int(fields[19]), (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), int(fields[1])


def snapshot(root_pid):
    # Some kernels omit task/*/children. Build the process relationship
    # from PPIDs instead, which also includes children of any Go thread.
    stats, children = {}, {}
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        pid = int(path.name)
        try:
            stats[pid] = process_stat(pid)
            children.setdefault(stats[pid][3], []).append(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
    pending, seen, result = [root_pid], set(), []
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            state, born, cpu, _ = stats[pid]
            if state == "Z":
                continue
            pending.extend(children.get(pid, []))
            values = {}
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
                k, _, v = line.partition(":")
                if k in {"Rss", "Pss"}:
                    values[k] = int(v.split()[0]) * 1024
            result.append({"pid": pid, "born": born, "cpu_s": cpu,
                           "name": Path(f"/proc/{pid}/comm").read_text().strip(),
                           "rss_bytes": values["Rss"], "pss_bytes": values["Pss"]})
        except (FileNotFoundError, ProcessLookupError, KeyError):
            pass
    return result


class Sampler:
    def __init__(self, pid):
        self.pid, self.stage, self.rows, self.known = pid, "startup", [], {}
        self.failure = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)
        self.thread.start()

    def sample(self):
        try:
            while not self.stop.is_set():
                processes = snapshot(self.pid)
                for p in processes:
                    self.known[p["pid"]] = p["born"]
                self.rows.append({"time": time.monotonic(), "stage": self.stage, "processes": processes})
                self.stop.wait(0.1)
        except Exception as error:
            self.failure = error
            self.stop.set()

    def finish(self):
        self.stop.set()
        self.thread.join()

    def metrics(self, stage):
        if self.failure is not None:
            raise RuntimeError("could not sample the complete process tree") from self.failure
        rows = [r for r in self.rows if r["stage"] == stage and r["processes"]]
        if not rows:
            raise RuntimeError(f"no process measurements for {stage}")
        result = {"samples": len(rows), "max_processes": max(len(r["processes"]) for r in rows)}
        result["webkit_web_process_counts"] = [
            sum(p["name"].startswith("WebKitWebProces") for p in r["processes"]) for r in rows
        ]
        for metric in ("rss_bytes", "pss_bytes"):
            totals = [sum(p[metric] for p in r["processes"]) for r in rows]
            result["peak_" + metric] = max(totals)
            result["median_" + metric] = statistics.median(totals)
        # Track by pid+start time, including a child that exits mid-stage.
        intervals = {}
        for row in rows:
            for p in row["processes"]:
                key = p["pid"], p["born"]
                first, last = intervals.get(key, (p["cpu_s"], p["cpu_s"]))
                intervals[key] = first, max(last, p["cpu_s"])
        result["sampled_cpu_s"] = sum(last - first for first, last in intervals.values())
        roles = {"gateway" if p["pid"] == self.pid else p["name"] for r in rows for p in r["processes"]}
        result["by_process_role"] = {}
        for role in sorted(roles):
            values = [sum(p["pss_bytes"] for p in r["processes"]
                          if ("gateway" if p["pid"] == self.pid else p["name"]) == role) for r in rows]
            result["by_process_role"][role] = {"median_pss_bytes": statistics.median(values), "peak_pss_bytes": max(values)}
        return result


def free_address():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{sock.getsockname()[1]}"


def ready(process, base, model_names):
    end = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < end:
        try:
            with OPENER.open(base + "/v1/models", timeout=1) as response:
                models = json.load(response)["data"]
            found = {m["id"].rsplit("/", 1)[-1]: m["id"] for m in models}
            if all(name in found for name in model_names):
                return [found[name] for name in model_names]
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.1)
    raise RuntimeError(f"gateway/plugin not ready (exit={process.poll()})")


def native_main_window(pid):
    if window_ids(pid, "magpie panel"):
        raise RuntimeError("an unrequested panel became visible")
    windows = window_ids(pid, "magpie")
    if len(windows) > 1:
        raise RuntimeError("duplicate main windows in the native main profile")
    return next(iter(windows), None)


def wait_for_native_main(process):
    deadline = time.monotonic() + 20
    while process.poll() is None and time.monotonic() < deadline:
        window = native_main_window(process.pid)
        if window is not None:
            return window
        time.sleep(.1)
    raise RuntimeError(f"native main window did not become visible (exit={process.poll()})")


def request(base, model, barrier=None, pause=0):
    if barrier:
        barrier.wait(timeout=30)
    body = json.dumps({"model": model, "stream": True,
                       "messages": [{"role": "user", "content": "synthetic performance fixture"}]}).encode()
    start = time.monotonic()
    req = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    digest, buffer, events, done = hashlib.sha256(), b"", 0, False
    with OPENER.open(req, timeout=120) as response:
        first = response.read(1)
        first_byte = time.monotonic() - start
        buffer += first
        while True:
            chunk = response.read(16384)
            buffer += chunk
            # Handle SSE comments and arbitrary transport boundaries.
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    done = True
                    continue
                event = json.loads(payload)
                for choice in event.get("choices", []):
                    content = choice.get("delta", {}).get("content", "")
                    if content:
                        digest.update(content.encode())
                        events += 1
            if not chunk:
                break
            if pause:
                time.sleep(pause)
    if not done or events != EVENTS or digest.hexdigest() != EXPECTED_HASH:
        raise RuntimeError(f"stream changed/truncated: done={done}, events={events}")
    return {"first_byte_ms": first_byte * 1000, "total_ms": (time.monotonic() - start) * 1000}


def run(binary, bun, concurrency, pause, heap_path=None, no_stats=False, settle_seconds=0,
        *, native_tray=False, native_main=False, mixed_plugins=False, expected_tray_renderers=None):
    if native_tray and native_main:
        raise ValueError("select a single native launch mode")
    native = native_tray or native_main
    launch = ("tray",) if native_tray else ("serve",)
    if native_main:
        launch = ("app", "providers")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.daemon_threads = True
    server.account_requests = {} if mixed_plugins else None
    server.account_lock = threading.Lock()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    upstream = f"http://127.0.0.1:{server.server_port}"
    sampler = process = None
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
            home = Path(temp)
            e = environment(home)
            if native:
                for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
                    e[key] = os.environ[key]
                e["GSETTINGS_BACKEND"] = "memory"
            if not no_stats:
                e.pop("MAGPIE_NO_STATS", None)
            address = free_address()
            e.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(bun), FAKE_BASE=upstream + "/v1",
                     FAKE_API=upstream + "/v1", GOMAXPROCS="4", MAGPIE_DRAIN="0",
                     HTTP_PROXY=upstream, HTTPS_PROXY=upstream,
                     http_proxy=upstream, https_proxy=upstream,
                     NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
            d = Path(e["XDG_CONFIG_HOME"]) / "magpie"
            d.mkdir(parents=True)
            (d / "settings.json").write_text(json.dumps({"noStats": no_stats}))
            plugins = [FAKE_PLUGIN]
            model_names = ["fake-1"]
            accounts = {
                "fakeco" + suffix: {"type": "api", "key": "synthetic-key" + suffix}
                for suffix in ("", "#second", "#third")}
            if mixed_plugins:
                plugins.append(SECOND_PLUGIN)
                model_names.append("lite-fixture-alt-1")
                accounts["lite-fixture-alt"] = {"type": "api", "key": ALT_KEY}
            (d / "plugins.json").write_text(json.dumps({"plugins": [{"spec": str(p)} for p in plugins]}))
            (d / "plugin-auth.json").write_text(json.dumps(accounts))
            with (home / "gateway.log").open("w+") as log:
                start = time.monotonic()
                process = subprocess.Popen([str(binary), *launch],
                                           env=e, stdout=log, stderr=log)
                sampler = Sampler(process.pid)
                try:
                    base = "http://" + address
                    models = ready(process, base, model_names)
                    startup = time.monotonic() - start
                    sampler.stage = "warmup"
                    if native_main:
                        window = wait_for_native_main(process)
                    for model in models:
                        request(base, model)
                    if native_main:
                        time.sleep(MAIN_SETTLE_SECONDS)
                        if native_main_window(process.pid) != window:
                            raise RuntimeError("the main window changed before measurement")
                    if mixed_plugins:
                        with server.account_lock:
                            server.account_requests.clear()
                    sampler.stage = "idle"
                    time.sleep(2)
                    sampler.stage = "load"
                    barrier = threading.Barrier(concurrency)
                    with ThreadPoolExecutor(max_workers=concurrency) as pool:
                        futures = [pool.submit(request, base, models[i % len(models)], barrier, pause)
                                   for i in range(concurrency)]
                        latencies = [f.result() for f in futures]
                    sampler.stage = "rest"
                    result = {"concurrency": concurrency, "startup_to_plugin_ready_ms": startup * 1000,
                              "idle": sampler.metrics("idle"), "load": sampler.metrics("load"),
                              "requests": latencies, "all_streams_verified": True}
                    if mixed_plugins:
                        with server.account_lock:
                            counts = dict(server.account_requests)
                        if (counts.get(ALT_KEY, 0) != concurrency // 2
                                or sum(counts.get(k, 0) for k in FAKE_KEYS) != (concurrency + 1) // 2):
                            raise RuntimeError(f"load did not use both provider plugins as expected: {counts}")
                        result["synthetic_account_requests"] = counts
                    if settle_seconds:
                        result["post_load_idle"] = []
                        elapsed = 0
                        while elapsed < settle_seconds:
                            duration = min(10, settle_seconds - elapsed)
                            stage = f"settle-{elapsed}-{elapsed + duration}"
                            sampler.stage = stage
                            time.sleep(duration)
                            elapsed += duration
                            result["post_load_idle"].append({"elapsed_seconds": elapsed,
                                                           **sampler.metrics(stage)})
                    if native_main:
                        if native_main_window(process.pid) != window:
                            raise RuntimeError("the main window changed during measurement")
                        result.update(main_window_xid=window, pre_load_settle_seconds=MAIN_SETTLE_SECONDS)
                    roles = result["load"]["by_process_role"]
                    if not any(name == "bun" or name.startswith("bun-") for name in roles):
                        raise RuntimeError("Bun child was not measured")
                    if expected_tray_renderers is not None:
                        stages = [result["idle"], result["load"], *result.get("post_load_idle", [])]
                        for metrics in stages:
                            counts = metrics["webkit_web_process_counts"]
                            if set(counts) != {expected_tray_renderers}:
                                raise RuntimeError(f"wanted {expected_tray_renderers} tray renderers, measured {counts}")
                    elif native and not any(name.startswith("WebKitWebProces") for name in roles):
                        raise RuntimeError("native WebKit child was not measured")
                    if heap_path:
                        # Diagnostics run after measured load, so a forced
                        # collection cannot lower the recorded load peak.
                        with OPENER.open(base + "/v1/magpie/heap", timeout=120) as response:
                            stats = json.loads(response.headers["X-Magpie-Heap-Stats"])
                            profile = response.read()
                        heap_path.parent.mkdir(parents=True, exist_ok=True)
                        heap_path.write_bytes(profile)
                        result["post_load_go_heap"] = stats
                    return result
                except Exception:
                    log.flush()
                    log.seek(0)
                    print(log.read()[-5000:], file=sys.stderr)
                    raise
                finally:
                    if process.poll() is None:
                        process.send_signal(signal.SIGTERM)
                        try:
                            process.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    sampler.finish()
                    # End only fixture descendants with the same start time.
                    for pid, born in sampler.known.items():
                        try:
                            state, current, _, _ = process_stat(pid)
                            if state != "Z" and current == born:
                                os.kill(pid, signal.SIGKILL)
                        except (FileNotFoundError, ProcessLookupError):
                            pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("lite", type=Path)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--lite-bun", type=Path, help="alternate candidate runtime for a controlled runtime experiment")
    parser.add_argument("--note", default="upstream versus Lite, identical runtime")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[5, 30])
    parser.add_argument("--pause-ms", type=float, default=5, help="consumer pause per 16 KiB read")
    parser.add_argument("--heap-dir", type=Path, help="collect Go profiles after each measured load")
    parser.add_argument("--no-stats", action="store_true", help="set the noStats privacy preference; DO_NOT_TRACK always disables telemetry")
    parser.add_argument("--settle-seconds", type=int, default=0, help="also observe post-load idle in windows of up to 10 seconds")
    native = parser.add_mutually_exclusive_group()
    native.add_argument("--native-tray", action="store_true", help="measure native tray with no window requested in a private display session")
    native.add_argument("--native-main", action="store_true", help="launch the native Providers window without requesting the panel in a private display session")
    parser.add_argument("--deferred-tray-panel", action="store_true",
                        help="verify one control renderer and zero Lite renderers in the native tray comparison")
    parser.add_argument("--mixed-plugins", action="store_true", help="alternate requests across two provider plugins with synthetic accounts")
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("this collector requires Linux /proc; other platforms need native collectors")
    if args.trials < 1 or any(n < 1 for n in args.concurrency) or args.pause_ms < 0 or args.settle_seconds < 0:
        parser.error("trials/concurrency must be positive, pause must be non-negative")
    if (args.native_tray or args.native_main) and not all(
        os.environ.get(k) for k in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")
    ):
        parser.error("native profiles require the private Xvfb and D-Bus session described in README-native.md")
    if args.mixed_plugins and min(args.concurrency) < 2:
        parser.error("mixed plugins need at least two concurrent requests")
    if args.deferred_tray_panel and not args.native_tray:
        parser.error("--deferred-tray-panel needs --native-tray")
    binaries = {"upstream": args.upstream.resolve(), "lite": args.lite.resolve()}
    runtimes = {"upstream": args.bun.resolve(), "lite": (args.lite_bun or args.bun).resolve()}
    profile = "native Linux tray without opening either window" if args.native_tray else "headless gateway"
    if args.native_main:
        profile = "native Linux with the Providers window visible and no panel requested"
    result = {"platform": platform.platform(), "profile": profile + " + real upstream Bun plugin host",
              "collected_at_utc": datetime.now(timezone.utc).isoformat(),
              "no_stats_setting": args.no_stats, "telemetry_enabled": False,
              "local_usage_settings": "upstream defaults, unchanged on both variants",
              "post_load_idle_seconds": args.settle_seconds,
              "limits": "RSS sums shared pages; PSS apportions them. CPU is sampled. Window-open latency is measured separately.",
              "python": platform.python_version(), "comparison": args.note,
              "runtimes": {name: {"version": subprocess.check_output([str(p), "--version"], text=True).strip(),
                                   "launcher_sha256": digest_file(p)} for name, p in runtimes.items()},
              "gomaxprocs": 4, "cpu_affinity_count": len(os.sched_getaffinity(0)),
              "fixture_plugin_sha256": digest_file(FAKE_PLUGIN),
              "content_bytes_per_request": len(TEXT) * EVENTS, "pause_per_16k_ms": args.pause_ms,
              "binaries": {name: {"sha256": digest_file(p), "bytes": p.stat().st_size} for name, p in binaries.items()},
              "runs": []}
    if args.mixed_plugins:
        result["second_plugin_sha256"] = digest_file(SECOND_PLUGIN)
    expected_renderers = {"upstream": 1, "lite": 0} if args.deferred_tray_panel else {}
    if expected_renderers:
        result["expected_tray_renderers"] = expected_renderers
    for trial in range(args.trials):
        for concurrency in args.concurrency:
            # Alternate the order to reduce warm-cache and order effects.
            names = list(binaries) if trial % 2 == 0 else list(reversed(binaries))
            for name in names:
                print(f"{name}: trial {trial + 1}, concurrency {concurrency}", flush=True)
                heap_path = args.heap_dir / f"{name}-{concurrency}-{trial + 1}.pb.gz" if args.heap_dir else None
                row = run(binaries[name], runtimes[name], concurrency, args.pause_ms / 1000,
                          heap_path, args.no_stats, args.settle_seconds,
                          native_tray=args.native_tray, native_main=args.native_main,
                          mixed_plugins=args.mixed_plugins, expected_tray_renderers=expected_renderers.get(name))
                result["runs"].append({"variant": name, "trial": trial + 1, **row})
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Saved {len(result['runs'])} verified runs to {args.out}")
