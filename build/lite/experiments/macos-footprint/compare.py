#!/usr/bin/env python3
"""Compare only verified Go, Bun and WebKit footprint on a real native fixture."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
import ctypes
import json
import os
from pathlib import Path
import platform
import shlex
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "build/lite"))
import benchmark as fixture
from sandbox import environment


SCOPE = "verified Go, Bun and owned WebKit processes only; macOS physical footprint charges"


class Rusage(ctypes.Structure):
    # Apple's rusage_info_v0, in sys/resource.h. CPU times and identity
    # fields are distinct from resident and physical footprint bytes.
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        "user", "system", "idle_wakeups", "interrupt_wakeups", "pageins", "wired",
        "resident", "footprint", "born", "exited")]


class Reader:
    def __init__(self):
        self.proc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        self.proc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        self.proc.proc_listchildpids.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        self.proc.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        self.bun_identities = {}

    def one(self, pid):
        row = Rusage()
        if self.proc.proc_pid_rusage(pid, 0, ctypes.byref(row)) != 0:
            raise OSError(ctypes.get_errno(), f"fixture PID {pid} footprint access failed")
        if not row.born or row.exited or not row.footprint:
            raise RuntimeError(f"fixture PID {pid} no longer has a live footprint")
        return {"pid": pid, "born": row.born, "physical_footprint_bytes": row.footprint}

    def bun_children(self, pid, bun):
        values = (ctypes.c_int * 128)()
        count = self.proc.proc_listchildpids(pid, values, ctypes.sizeof(values))
        if count <= 0 or count >= len(values):
            raise RuntimeError("could not enumerate the fixture's immediate children")
        pids = set()
        for child in values[:count]:
            if child <= 0:
                continue
            path = ctypes.create_string_buffer(4096)
            if self.proc.proc_pidpath(child, path, len(path)) > 0:
                if Path(os.fsdecode(path.value)).resolve() == bun:
                    pids.add(child)
        if not pids:
            raise RuntimeError("no child matched the pinned Bun executable")
        return sorted(pids)

    def sample(self, process, trace, bun):
        state = read_trace(trace, process.pid)
        if process.poll() is not None or not state:
            raise RuntimeError("native fixture or owned WebKit registry unavailable during measurement")
        view = state["views"]
        groups = {"go": [process.pid], "bun": self.bun_children(process.pid, bun),
                  **{f"webkit_{kind}": view[kind] for kind in ("web", "network", "gpu")}}
        entries = [(role, pid) for role, pids in groups.items() for pid in pids]
        if len({pid for _, pid in entries}) != len(entries):
            raise RuntimeError("one verified PID was attributed to multiple roles")
        rows = []
        for role, pid in entries:
            row = self.one(pid)
            rows.append({"role": role, **row})
            if role == "bun":
                self.bun_identities[pid] = row["born"]
        after = read_trace(trace, process.pid)
        if not after or view != after["views"]:
            raise RuntimeError("owned WebKit identities changed while reading the sample")
        return rows

    def stop_bun(self):
        for pid, born in self.bun_identities.items():
            try:
                row = self.one(pid)
            except OSError as error:
                if error.errno == 3:  # ESRCH
                    continue
                raise
            except RuntimeError:
                continue  # Process finished between identity and footprint reads.
            if row["born"] == born:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def read_trace(path, pid):
    try:
        state = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    view = state.get("views")
    if (state.get("pid") != pid or not view or not view["ready"] or not view["web"]
            or not view["network"] or time.time_ns() - state["unix_ns"] > 2_000_000_000):
        return None
    return state


def summarize(samples):
    if not samples:
        raise RuntimeError("no ownership-verified samples")
    totals = [sum(row["physical_footprint_bytes"] for row in sample) for sample in samples]
    roles = sorted({row["role"] for sample in samples for row in sample})
    return {"samples": len(samples), "subset_peak_bytes": max(totals),
            "subset_median_bytes": statistics.median(totals), "by_role_peak_bytes": {
                role: max(sum(row["physical_footprint_bytes"] for row in sample if row["role"] == role)
                          for sample in samples) for role in roles}}


def run(binary, bun, concurrency, log_path):
    reader = Reader()
    with tempfile.TemporaryDirectory(prefix="magpie-mac-owned-") as temp, \
            fixture.ThreadingHTTPServer(("127.0.0.1", 0), fixture.Vendor) as server:
        server.daemon_threads = True
        server.account_requests = {}
        server.account_lock = threading.Lock()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            home = Path(temp)
            trace = home / "webkit.json"
            env = environment(home)
            address = fixture.free_address()
            proxy = f"http://127.0.0.1:{server.server_port}"
            env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(bun), FAKE_API=proxy + "/v1",
                       FAKE_BASE=proxy + "/v1", MAGPIE_DRAIN="0", GOMAXPROCS="4",
                       CFFIXED_USER_HOME=str(home), MAGPIE_LITE_MAC_FOOTPRINT=str(trace),
                       HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy,
                       NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
            config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
            config.mkdir(parents=True)
            (config / "settings.json").write_text(json.dumps({"noStats": True}), encoding="utf-8")
            (config / "plugins.json").write_text(json.dumps({"plugins": [
                {"spec": str(fixture.FAKE_PLUGIN)}, {"spec": str(fixture.SECOND_PLUGIN)}]}), encoding="utf-8")
            accounts = {"fakeco" + name: {"type": "api", "key": "synthetic-key" + name}
                        for name in ("", "#second", "#third")}
            accounts["lite-fixture-alt"] = {"type": "api", "key": fixture.ALT_KEY}
            (config / "plugin-auth.json").write_text(json.dumps(accounts), encoding="utf-8")
            with log_path.open("w", encoding="utf-8") as log:
                process = subprocess.Popen([str(binary), "app", "providers"], env=env, stdout=log, stderr=log)
                try:
                    base = "http://" + address
                    models = fixture.ready(process, base, ["fake-1", "lite-fixture-alt-1"])
                    deadline = time.monotonic() + 30
                    while not read_trace(trace, process.pid):
                        if process.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError("native main window never reported a loaded WebView")
                        time.sleep(.1)
                    for model in models:
                        fixture.request(base, model)
                    idle = []
                    for _ in range(10):
                        idle.append(reader.sample(process, trace, bun))
                        time.sleep(.2)
                    with server.account_lock:
                        server.account_requests.clear()
                    barrier = threading.Barrier(concurrency)
                    with ThreadPoolExecutor(max_workers=concurrency) as pool:
                        futures = [pool.submit(fixture.request, base, models[i % 2], barrier, .005)
                                   for i in range(concurrency)]
                        load = []
                        while any(not f.done() for f in futures):
                            load.append(reader.sample(process, trace, bun))
                            wait(futures, timeout=.2)
                        requests = [f.result() for f in futures]
                    counts = dict(server.account_requests)
                    if (counts.get(fixture.ALT_KEY, 0) != concurrency // 2
                            or sum(counts.get(key, 0) for key in fixture.FAKE_KEYS) != (concurrency + 1) // 2):
                        raise RuntimeError("fixture load did not use both provider plugins")
                    return {"concurrency": concurrency, "idle": summarize(idle), "load": summarize(load),
                            "synthetic_account_requests": counts, "requests": requests,
                            "idle_samples": idle, "load_samples": load, "all_streams_verified": True}
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    reader.stop_bun()
        finally:
            server.shutdown()


def build(source, log_path, lite):
    with tempfile.TemporaryDirectory(prefix="mac-owned-overlay-") as tmp:
        scratch = Path(tmp)
        script = source / "build/darwin/footprint-overlay.sh"
        subprocess.run(["sh", str(script), str(scratch)], cwd=source, check=True, stdout=subprocess.DEVNULL)
        overlay = scratch / "overlay.json"
        replace = json.loads(overlay.read_text(encoding="utf-8"))["Replace"]
        app = source / "internal/gui/app.go"
        text = app.read_text(encoding="utf-8")
        anchor = "\treturn h.app.Run()\n"
        if text.count(anchor) != 1:
            raise RuntimeError(f"ambiguous native application startup in {source}")
        entry = scratch / "app.go"
        hook = ("\th.app.Event.OnApplicationEvent(events.Common.ApplicationStarted, func(*application.ApplicationEvent) {\n"
                "\t\tstartLiteFootprintProbe()\n\t})\n")
        entry.write_text(text.replace(anchor, hook + anchor), encoding="utf-8")
        replace[str(app)] = str(entry)
        trace = scratch / "owned_trace_darwin.go"
        trace.write_bytes((HERE / "owned_trace_darwin.go.txt").read_bytes())
        replace[str(app.with_name(trace.name))] = str(trace)
        overlay.write_text(json.dumps({"Replace": replace}), encoding="utf-8")
        shell_flag = "F=" + shlex.quote(f"-overlay={overlay}") + ";"
        with log_path.open("w", encoding="utf-8") as log:
            subprocess.run(["make", "app", "VERSION=dev", "OVERLAY=" + shell_flag,
                            "ASSET_FLAGS=--lite" if lite else "ASSET_FLAGS="],
                           cwd=source, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1800)
    return source / "magpie.app/Contents/MacOS/magpie"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True, help="pristine pinned source worktree")
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("run on a disposable macOS runner as its ordinary user")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    destination = out / "comparison.json"
    result = {"scope": SCOPE, "whole_application": False, "platform": platform.platform(),
              "launch": "app providers", "runs": [], "status": "incomplete", "commits": {},
              "trace_sha256": fixture.digest_file(HERE / "owned_trace_darwin.go.txt")}
    try:
        bun = args.bun.resolve(strict=True)
        result["bun_version"] = subprocess.check_output([str(bun), "--version"], text=True).strip()
        variants = {}
        for label, source in (("upstream", args.upstream.resolve(strict=True)), ("lite", ROOT)):
            result["commits"][label] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
            variants[label] = build(source, out / f"{label}-build.log", lite=label == "lite")
        result["binaries"] = {label: {"sha256": fixture.digest_file(binary), "bytes": binary.stat().st_size}
                              for label, binary in variants.items()}
        for concurrency in (5, 30):
            order = ("upstream", "lite") if concurrency == 5 else ("lite", "upstream")
            for label in order:
                row = run(variants[label], bun, concurrency, out / f"{label}-{concurrency}.log")
                result["runs"].append({"variant": label, **row})
        result["status"] = "passed"
    except Exception as error:
        result.update(status="failed", error=str(error))
    finally:
        destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Status {result['status']}. {SCOPE}. Verified runs {len(result['runs'])}.")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
