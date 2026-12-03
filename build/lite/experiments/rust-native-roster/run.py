#!/usr/bin/env python3
"""Run a real, visible C/Tk Providers roster and its Rust/Bun backend together."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError

HERE = Path(__file__).resolve().parent


def ensure(condition, description):
    if not condition:
        raise RuntimeError(description)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def stat_tree(root, born):
    rows = benchmark.snapshot(root)
    ensure(any([row["pid"], row["born"]] == [root, born] for row in rows),
           "measured root disappeared or was replaced")
    return rows


class CombinedSampler:
    def __init__(self, roots, bun):
        self.roots = {role: (pid, benchmark.process_stat(pid)[1]) for role, pid in roots.items()}
        self.bun = (bun.stat().st_dev, bun.stat().st_ino)
        self.phase = "idle"
        self.begin = time.monotonic_ns()
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.failure = None

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, kind, *_error):
        self.stop.set()
        self.thread.join()
        if self.failure and kind is None:
            raise RuntimeError("process attribution failed") from self.failure

    def collect(self):
        try:
            while not self.stop.is_set():
                start = time.monotonic_ns()
                phase = self.phase
                processes = {role: stat_tree(pid, born) for role, (pid, born) in self.roots.items()}
                end = time.monotonic_ns()
                all_pids = [p["pid"] for rows in processes.values() for p in rows]
                ensure(len(all_pids) == len(set(all_pids)), "sampled process trees overlap")
                backend = processes["gateway"]
                child = [p for p in backend if p["pid"] != self.roots["gateway"][0]]
                ensure(len(child) == 1, "expected exactly the Rust gateway and one Bun host")
                identity = Path(f"/proc/{child[0]['pid']}/exe").stat()
                ensure((identity.st_dev, identity.st_ino) == self.bun, "wrong Bun executable")
                if "roster" in processes:
                    ensure(len(processes["roster"]) == 1
                           and processes["roster"][0]["name"].startswith("tclsh"),
                           "the expected single Tclsh/Tk process was not measured")
                app = backend + processes.get("roster", [])
                self.samples.append({
                    "phase": phase, "time_ms": (start - self.begin) / 1e6,
                    "read_span_ms": (end - start) / 1e6, "processes": processes,
                    **{metric: sum(row[metric] for row in app) for metric in ("pss_bytes", "rss_bytes")},
                })
                self.stop.wait(.1)
        except Exception as error:
            self.failure = error
            self.stop.set()

    def metrics(self, phase):
        rows = [row for row in self.samples if row["phase"] == phase]
        ensure(rows, f"no {phase} process samples")
        peak = max(rows, key=lambda row: row["pss_bytes"])
        cpu = defaultdict(list)
        for tick in rows:
            for role in ("gateway", "roster"):
                for process in tick["processes"].get(role, []):
                    cpu[(process["pid"], process["born"])].append(process["cpu_s"])
        return {
            "samples": len(rows),
            "median_pss_bytes": statistics.median(row["pss_bytes"] for row in rows),
            "peak_pss_bytes": peak["pss_bytes"],
            "peak_rss_bytes": max(row["rss_bytes"] for row in rows),
            "peak_sample": peak,
            "maximum_read_span_ms": max(row["read_span_ms"] for row in rows),
            "sampled_cpu_s": sum(max(times) - min(times) for times in cpu.values()),
        }


def vendor_counts(vendor, *, reset=False):
    with vendor.account_lock:
        result = vendor.account_requests.copy()
        if reset:
            vendor.account_requests.clear()
        return result


def check_uploads(report, n):
    events = report.read_text().splitlines()
    ensure(len(events) == 2 * n and events.count("opened") == n and events.count("complete") == n,
           f"expected {n} opened and completed uploads")
    return {"opened": n, "complete": n}


def fixture_environment(home, vendor, args, uploads, key, nonce, *, indexed):
    upstream = f"http://127.0.0.1:{vendor.server_port}"
    address = benchmark.free_address()
    base = upstream + "/v1"
    env = benchmark.environment(home)
    env.pop("MAGPIE_NO_STATS", None)
    env.update(
        MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun), FAKE_BASE=base, FAKE_API=base,
        GOMAXPROCS="4", MAGPIE_DRAIN="0", HTTP_PROXY=upstream, HTTPS_PROXY=upstream,
        http_proxy=upstream, https_proxy=upstream, NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost", MAGPIE_LITE_RUST_FIXTURE="1",
        MAGPIE_LITE_RUST_CATALOG=str(args.catalog), MAGPIE_LITE_NATIVE_UPLOAD="socket",
        MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(uploads), MAGPIE_LITE_RUST_ROSTER_KEY=key,
        MAGPIE_LITE_RUST_ROSTER_NONCE=nonce,
    )
    config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
    config.mkdir(parents=True)
    write_json(config / "settings.json", {"noStats": False})
    write_json(config / "plugins.json", {"plugins": [{"spec": str(path)} for path in
                                                     (benchmark.FAKE_PLUGIN, benchmark.SECOND_PLUGIN)]})
    accounts = {"fakeco" + suffix: {"type": "api", "key": key} for suffix, key in
                zip(("", "#second", "#third"), benchmark.FAKE_KEYS)}
    accounts["lite-fixture-alt"] = {"type": "api", "key": benchmark.ALT_KEY}
    write_json(config / "plugin-auth.json", accounts)
    if indexed:
        (home / "catalog-indexed.fixture").write_text("1\n")
    return address, env


def active_fakeco(logins):
    active, = (row["home"] for row in json.loads(logins)
               if row["agent"] == "plugin:fakeco" and row.get("first"))
    return active


def seed_logins(args):
    vendor = ThreadingHTTPServer(("127.0.0.1", 0), benchmark.Vendor)
    vendor.account_requests = None
    thread = threading.Thread(target=vendor.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
            home = Path(temp).resolve()
            key = secrets.token_hex(16)
            address, env = fixture_environment(home, vendor, args, home / "uploads", key, "", indexed=False)
            web = benchmark.free_address()
            while web == address:
                web = benchmark.free_address()
            env.update(MAGPIE_BUN=str(args.bun_exe), MAGPIE_WEB_KEY=key,
                       MAGPIE_PLUGIN_CATALOG="off", DO_NOT_TRACK="1")
            api = window.WebAPI(web)
            with (args.out / "go-account-seeder.log").open("w") as log:
                process = subprocess.Popen([str(args.account_seed_go), "web", "--addr", web, "--no-open"],
                                           env=env, stdout=log, stderr=log, start_new_session=True)
                try:
                    benchmark.ready(process, "http://" + address, ["fake-1", "lite-fixture-alt-1"])
                    window.wait("Go account seeder session", lambda: api.read("/?k=" + key))
                    initial = window.providers(api.call("/api/providers?wait=1"))
                    ensure(set(initial) == {"fakeco", "lite-fixture-alt"}, "Go did not load both plugins")
                    api.call("/api/login/switch", {"agent": "plugin:fakeco", "user": "API key …-key"})
                    config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
                    logins = (config / "logins.json").read_bytes()
                    ensure({(row["agent"], row["home"]) for row in json.loads(logins)} == {
                        ("plugin:fakeco", "fakeco"), ("plugin:fakeco", "fakeco#second"),
                        ("plugin:fakeco", "fakeco#third"), ("plugin:lite-fixture-alt", "lite-fixture-alt"),
                    }, "Go did not write all four plugin accounts")
                    ensure(active_fakeco(logins) == "fakeco", "Go did not save the initial active account")
                    return logins
                finally:
                    window.stop_magpie(process)
    finally:
        vendor.shutdown()
        vendor.server_close()
        thread.join()


def inspect_window(args, name, auth, ready):
    result = subprocess.run([str(args.xwininfo), "-display", name, "-id", str(ready["xid"])],
                            env={"XAUTHORITY": str(auth), "LC_ALL": "C"},
                            check=True, capture_output=True, text=True, timeout=2)
    ensure("Map State: IsViewable" in result.stdout, "the native roster is hidden during the test")
    return {"xid": ready["xid"], "geometry": ready["bounds"], "map_state": "IsViewable"}


def try_forbidden(addr, key):
    try:
        window.WebAPI(addr).call("/api/providers?wait=1")
    except HTTPError as error:
        ensure(error.code == 403, "unexpected unauthenticated roster status")
    else:
        raise RuntimeError("roster unexpectedly available without a fixture login")
    api = window.WebAPI(addr)
    api.read("/?k=" + key)
    try:
        api.call("/api/login/switch", {"agent": "fakeco", "user": "no such synthetic account"})
    except HTTPError as error:
        ensure(error.code == 400, "unexpected unknown fixture account status")
    else:
        raise RuntimeError("roster accepted an unknown synthetic account")
    return api


def run_one(args, mode, out, logins):
    out.mkdir()
    key = secrets.token_hex(16)
    nonce = secrets.token_hex(16)
    result = {"passed": False, "mode": mode, "concurrency": args.concurrency, "checks": {}}
    report = out / "uploads.txt"
    vendor = ThreadingHTTPServer(("127.0.0.1", 0), benchmark.Vendor)
    vendor.account_lock = threading.Lock()
    vendor.account_requests = {}
    thread = threading.Thread(target=vendor.serve_forever, daemon=True)
    thread.start()
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
            home = Path(temp).resolve()
            address, child_env = fixture_environment(home, vendor, args, report, key, nonce,
                                                     indexed=(mode != "control"))
            if mode == "persisted":
                child_env["MAGPIE_LITE_RUST_PERSIST_ACCOUNTS"] = "1"
                config = Path(child_env["XDG_CONFIG_HOME"]) / "magpie"
                (config / "logins.json").write_bytes(logins)
            origin = "http://" + address
            with (out / "gateway.log").open("w") as log:
                start = time.monotonic()
                process = subprocess.Popen([str(args.binary), "serve"], env=child_env, stdout=log,
                                           stderr=log, start_new_session=True)
                try:
                    models = benchmark.ready(process, origin, ["fake-1", "lite-fixture-alt-1"])
                    checks = result["checks"]
                    checks["ready_ms"] = (time.monotonic() - start) * 1000
                    api = try_forbidden(address, key)
                    initial = window.providers(api.call("/api/providers?wait=1"))
                    baseline = {pid: window.row_state(row) for pid, row in initial.items()}
                    expected = {"fakeco": (3, 3), "lite-fixture-alt": (1, 1)}
                    ensure(set(baseline) == set(expected), "wrong fixture providers in the roster")
                    for pid, row in baseline.items():
                        ensure(row["ready"] and row["agent"] == pid
                               and row["account"] == "API key …-key"
                               and (len(row["logins"]), len(row["models"])) == expected[pid],
                               f"wrong real roster fields for {pid}")
                    checks["initial_roster"] = baseline
                    checks["session_guards"] = ["missing cookie rejected", "unknown account rejected"]
                    window_args = argparse.Namespace(out=out, xvfb=args.xvfb,
                                                   ui_executable=args.ui_executable, screenshot=False)

                    def load(app, display, name, auth, ready):
                        checks["visible_before_load"] = inspect_window(args, name, auth, ready)
                        checks["warmup"] = [benchmark.request(origin, model) for model in models]
                        ensure(vendor_counts(vendor, reset=True) == {
                            benchmark.FAKE_KEYS[0]: 1, benchmark.ALT_KEY: 1}, "wrong warmup accounts")
                        roots = {"gateway": process.pid, "roster": app.pid, "display": display.pid}
                        with CombinedSampler(roots, args.bun_exe) as sampler:
                            time.sleep(2 if not args.smoke else .25)
                            sampler.phase = "load"
                            gate = threading.Barrier(args.concurrency)
                            with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
                                futures = [pool.submit(benchmark.request, origin, models[i % len(models)], gate, .005)
                                           for i in range(args.concurrency)]
                                checks["load_flows"] = [future.result() for future in futures]
                            sampler.phase = "rest"
                        write_json(out / "samples.json", sampler.samples)
                        checks["memory"] = {phase: sampler.metrics(phase) for phase in ("idle", "load")}
                        required = {benchmark.FAKE_KEYS[0]: args.concurrency // 2,
                                    benchmark.ALT_KEY: args.concurrency // 2}
                        counts = vendor_counts(vendor, reset=True)
                        ensure(counts == required, f"wrong measured vendor accounts: {counts}")
                        checks["load_accounts"] = counts
                        checks["before_switch_uploads"] = check_uploads(report, args.concurrency + 2)
                        checks["visible_after_load"] = inspect_window(args, name, auth, ready)

                    def after_switch(app, _display, name, auth, ready):
                        current = window.providers(api.call("/api/providers?wait=1"))
                        ensure(window.row_state(current["lite-fixture-alt"]) == baseline["lite-fixture-alt"],
                               "wrong provider affected by account switch")
                        ensure(window.row_state(current["fakeco"])["account"] == "API key …cond",
                               "fixture did not select FakeCo's actual second slot")
                        fake = next(model for model in models if model.startswith("fakeco/"))
                        latency = benchmark.request(origin, fake)
                        accounts = vendor_counts(vendor)
                        ensure(accounts == {benchmark.FAKE_KEYS[1]: 1},
                               f"next real Bun request did not use selected credentials: {accounts}")
                        checks["after_switch_flow"] = {"vendor_accounts": accounts, **latency}
                        checks["after_switch_uploads"] = check_uploads(report, args.concurrency + 3)
                        checks["visible_after_switch"] = inspect_window(args, name, auth, ready)
                        if mode == "persisted":
                            ensure((config / "logins.json.bak").read_bytes() == logins,
                                   "the Go seed was not retained as the previous generation")
                            selected = active_fakeco((config / "logins.json").read_bytes())
                            ensure(selected == "fakeco#second", "the native switch was not persisted")
                            checks["persisted_selection"] = {"go_seed_backup": True, "slot": selected}
                        ensure(app.poll() is None, "native roster exited")

                    display_probe = window.load_display_probe(HERE / "ui/display")
                    window.run_window(window_args, display_probe, home, address, key, initial, api,
                                      checks, on_roster=load, on_switched=after_switch)
                    result["passed"] = True
                finally:
                    window.stop_magpie(process)
    except Exception as error:
        result["error"] = f"{type(error).__name__}: {error}".replace(key, "[fixture key]").replace(nonce, "[fixture cookie]")
        raise
    finally:
        vendor.shutdown()
        vendor.server_close()
        thread.join()
        write_json(out / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("repo", "binary", "bun", "catalog", "xvfb", "ui-executable", "socket-host", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--xwininfo", type=Path, default=Path("/usr/bin/xwininfo"))
    parser.add_argument("--bun-exe", type=Path, help="actual Bun executable for an exec-only launcher")
    parser.add_argument("--account-seed-go", type=Path, help="Go binary to seed the persisted trial's logins")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--mode", choices=("control", "indexed", "persisted"), action="append")
    parser.add_argument("--smoke", action="store_true", help="one visible trial with two full test streams")
    args = parser.parse_args()
    ensure(args.trials >= 1, "a positive trial count is required")
    for name, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, name, path.resolve(strict=name != "out"))
    args.bun_exe = args.bun_exe or args.bun
    args.concurrency = 2 if args.smoke else 30
    os.environ["MAGPIE_LITE_REPO"] = str(args.repo)
    sys.path.insert(0, str(HERE / "ui/harness"))
    global window, benchmark
    import rust_window as window
    benchmark = window.benchmark
    modes = args.mode or ["control"]
    if ("persisted" in modes) != bool(args.account_seed_go):
        parser.error("--mode persisted and --account-seed-go must be used together")
    args.out.mkdir(parents=True)
    logins = seed_logins(args) if args.account_seed_go else None
    hashes = {
        name: benchmark.digest_file(path) for name, path in {
            "gateway": args.binary, "bun": args.bun_exe, "bun_launcher": args.bun,
            "Bun_host": args.socket_host, "catalog": args.catalog,
            "native_launcher": args.ui_executable, "native_extension": args.ui_executable.with_name("libproviders.so"),
            "native_layout": args.ui_executable.with_name("providers.tcl"),
            "fakeco": benchmark.FAKE_PLUGIN, "alternate_provider": benchmark.SECOND_PLUGIN,
        }.items()
    }
    if args.account_seed_go:
        hashes["go_account_seeder"] = benchmark.digest_file(args.account_seed_go)
    summary = {"complete": False, "hashes": hashes, "repo": str(args.repo),
               "concurrency": args.concurrency, "runs": []}
    try:
        for trial in range(1, (1 if args.smoke else args.trials) + 1):
            for mode in modes if trial % 2 else reversed(modes):
                out = args.out / f"{trial:02d}-{mode}"
                row = run_one(args, mode, out, logins)
                load = row["checks"]["memory"]["load"]
                summary["runs"].append({"trial": trial, "result": f"{out.name}/result.json",
                                        "mode": mode, **load})
                print(f"{trial} {mode} visible roster + Rust/Bun peak PSS "
                      f"{load['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        summary["complete"] = True
    finally:
        write_json(args.out / "summary.json", summary)


if __name__ == "__main__":
    main()
