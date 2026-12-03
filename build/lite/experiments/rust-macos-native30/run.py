#!/usr/bin/env python3
"""Measure the actual Aqua Providers window with the portable Rust/Bun fixture."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from hashlib import file_digest, sha256
import importlib.util
import json
from math import ceil
import os
from pathlib import Path
import platform
import re
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = Path(__file__).resolve().parent
MODELS = ("fake-1", "lite-fixture-alt-1")
PROVIDERS = ("fakeco", "lite-fixture-alt")
CATALOG_SHA256 = "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"
MAX_OWNED_PROCESSES = 64


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_sources(args):
    required = json.loads((HERE / "source-inputs.json").read_bytes())
    for name, expected in required.items():
        require(digest(args.repo / name) == expected, "source input changed in " + name)
    archive = json.loads((args.repo / "docs/checks/2026-12-03/rust-portable-combined-linux/source-hashes.json").read_bytes())
    current = json.loads((args.gateway_source / "source-hashes.json").read_bytes())
    require(current["composed_sources"] == archive["composed_sources"], "portable gateway source set changed")
    for name, expected in current["composed_sources"].items():
        require(Path(name).name == name and digest(args.gateway_source / name) == expected,
                "portable gateway source changed in " + name)
    require(digest(args.binary) == args.binary_sha256, "the supplied Rust executable digest differs")
    require(digest(args.bun) == args.bun_sha256, "the supplied Bun executable digest differs")
    require(digest(args.catalog) == CATALOG_SHA256, "the bundled catalog differs from the Linux workload")
    version = subprocess.check_output([str(args.bun), "--version"], text=True).strip()
    require(version == "1.4.2", "the fixture requires Bun 1.4.2")
    return {"repository_inputs": required, "portable_sources": current["composed_sources"],
            "gateway_manifest_sha256": digest(args.gateway_source / "source-hashes.json"),
            "binary_sha256": args.binary_sha256, "bun_sha256": args.bun_sha256,
            "catalog_sha256": CATALOG_SHA256, "bun_version": version,
            "runner_sha256": digest(HERE / "run.py"), "ui_wrapper_sha256": digest(HERE / "window.py"),
            "window_probe_source_sha256": digest(HERE / "window-visible.m"),
            "runtime_helpers": {name: digest(HERE / name) for name in
                                ("cpu_time.py", "cpu-time-sources.json", "catalog_pair.py", "index-pins.json")}}


def resolve_ui_runtime(launcher):
    # Ask the selected interpreter independently of the window process.
    script = """import json, platform, sys, sysconfig
print(json.dumps({"executable": sys.executable, "base_prefix": sys.base_prefix,
                  "version": list(sys.version_info[:3]), "architecture": platform.machine(),
                  "framework": sysconfig.get_config_var("PYTHONFRAMEWORK"),
                  "framework_prefix": sysconfig.get_config_var("PYTHONFRAMEWORKPREFIX")}))
"""
    metadata = json.loads(subprocess.check_output([str(launcher), "-I", "-S", "-c", script], text=True, timeout=10))
    profiles_file = HERE / "python-runtime-images.json"
    profiles = json.loads(profiles_file.read_bytes())["profiles"]
    launcher_hash = digest(launcher)
    profile = next((row for row in profiles if row["launcher_sha256"] == launcher_hash
                    and row["version"] == metadata["version"] and row["framework"] == metadata["framework"]
                    and row["architecture"] == metadata["architecture"]), None)
    require(profile is not None, "the selected Python launcher is not a reviewed native runtime profile")
    require(metadata["architecture"] == platform.machine(), "the UI interpreter uses a different architecture")
    prefix = Path(metadata["base_prefix"]).resolve(strict=True)
    version = ".".join(str(value) for value in metadata["version"][:2])
    require(prefix.name == version and prefix.parent.name == "Versions"
            and prefix.parent.parent.name == metadata["framework"] + ".framework"
            and launcher.parent == prefix / "bin", "the selected interpreter is outside its declared Framework")
    relative = Path(profile["runtime_relative_path"])
    require(not relative.is_absolute() and ".." not in relative.parts, "invalid reviewed Framework runtime path")
    runtime = (prefix / relative).resolve(strict=True)
    require(runtime.is_relative_to(prefix), "the Aqua runtime leaves the selected interpreter Framework")
    require(Path(metadata["executable"]).resolve(strict=True) in {launcher, runtime},
            "the isolated interpreter reported another executable")
    runtime_hash = digest(runtime)
    require(runtime_hash == profile["runtime_sha256"], "the Aqua runtime differs from the reviewed image")
    architectures = {name: subprocess.check_output(["/usr/bin/lipo", "-archs", str(path)], text=True, timeout=5).split()
                     for name, path in (("launcher", launcher), ("runtime", runtime))}
    require(all(metadata["architecture"] in values for values in architectures.values()),
            "the launcher or Aqua runtime does not contain the native architecture")
    return runtime, {"metadata": metadata, "framework": str(prefix), "launcher_path": str(launcher),
                     "launcher_sha256": launcher_hash, "runtime_path": str(runtime), "runtime_sha256": runtime_hash,
                     "image_architectures": architectures, "reviewed_profile_sha256": digest(profiles_file),
                     "profile_evidence": profile["evidence"]}


class Footprints:
    def __init__(self, native, roots, images, cpu_clock):
        self.native = native
        self.cpu_clock = cpu_clock
        self.reader = native.Reader()
        self.proc = self.reader.proc
        self.proc.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
        self.proc.proc_listpids.restype = ctypes.c_int
        self.roots = {role: (pid, self.reader.one(pid)["born"]) for role, pid in roots.items()}
        self.images = {role: (path.stat().st_dev, path.stat().st_ino) for role, path in images.items()}
        self.root_images = {}
        for role, (pid, born) in self.roots.items():
            actual, identity = self.image(pid)
            expected = images[role]
            self.root_images[role] = {
                "pid": pid, "born": born,
                "expected": {"path": str(expected), "device": self.images[role][0],
                             "inode": self.images[role][1], "sha256": digest(expected)},
                "actual": {"path": str(actual), "device": identity[0], "inode": identity[1],
                           "sha256": digest(actual)},
            }
        self.identities = {}

    def children(self, pid):
        values = (ctypes.c_int * MAX_OWNED_PROCESSES)()
        # libproc's PROC_PPID_ONLY returns bytes, unlike some convenience APIs.
        size = self.proc.proc_listpids(6, pid, values, ctypes.sizeof(values))
        require(0 <= size < ctypes.sizeof(values) and size % ctypes.sizeof(ctypes.c_int) == 0,
                "could not enumerate every child of the owned fixture")
        return {int(child) for child in values[:size // ctypes.sizeof(ctypes.c_int)] if child > 0}

    def tree(self, root):
        seen, pending = set(), [root]
        while pending:
            pid = pending.pop()
            require(pid not in seen, "cycle or duplicate in the owned process tree")
            seen.add(pid)
            require(len(seen) <= MAX_OWNED_PROCESSES, "the fixture started too many owned processes")
            pending.extend(self.children(pid))
        return seen

    def image(self, pid):
        image = ctypes.create_string_buffer(4096)
        require(self.proc.proc_pidpath(pid, image, len(image)) > 0, "an owned executable could not be identified")
        path = Path(os.fsdecode(image.value)).resolve(strict=True)
        stat = path.stat()
        return path, (stat.st_dev, stat.st_ino)

    def usage(self, pid):
        usage = self.native.Rusage()
        if self.proc.proc_pid_rusage(pid, 0, ctypes.byref(usage)) != 0:
            raise OSError(ctypes.get_errno(), "an owned physical footprint read failed")
        require(usage.born and not usage.exited and usage.footprint, "an owned process exited during the sample")
        after = self.reader.one(pid)
        require(after["born"] == usage.born, "an owned PID changed identity during the sample")
        previous = self.identities.setdefault(pid, usage.born)
        require(previous == usage.born, "a measured PID was recycled")
        user_ns = self.cpu_clock.nanoseconds(usage.user)
        system_ns = self.cpu_clock.nanoseconds(usage.system)
        return {"pid": pid, "born": int(usage.born), "physical_footprint_bytes": int(usage.footprint),
                "resident_bytes": int(usage.resident), "user_time_mach_ticks": int(usage.user),
                "system_time_mach_ticks": int(usage.system), "user_time_ns": user_ns,
                "system_time_ns": system_ns, "cpu_seconds": (user_ns + system_ns) / 1e9}

    def sample(self):
        discovery = time.monotonic_ns()
        trees = {role: self.tree(pid) for role, (pid, _) in self.roots.items()}
        require(not trees["rust"] & trees["tk_python"], "the two application roots overlap")
        read_start = time.monotonic_ns()
        rows = []
        bun_count = 0
        for root_role, pids in trees.items():
            root_pid, root_birth = self.roots[root_role]
            for pid in sorted(pids):
                row = self.usage(pid)
                image, identity = self.image(pid)
                if pid == root_pid:
                    if row["born"] != root_birth or identity != self.images[root_role]:
                        details = {"role": root_role, "pid": pid, "expected_birth": root_birth,
                                   "actual_birth": row["born"], "expected": self.root_images[root_role]["expected"],
                                   "actual": {"path": str(image), "device": identity[0],
                                              "inode": identity[1], "sha256": digest(image)}}
                        raise RuntimeError("application root identity differs: " + json.dumps(details, sort_keys=True))
                    role = root_role
                elif root_role == "rust" and identity == self.images["bun"]:
                    role = "bun"
                    bun_count += 1
                else:
                    role = root_role + "_child"
                rows.append({"role": role, "image": str(image), **row})
        read_end = time.monotonic_ns()
        require(bun_count == 1, "the Rust process tree must contain exactly the supplied Bun executable")
        require(trees == {role: self.tree(pid) for role, (pid, _) in self.roots.items()},
                "application membership changed while reading a sample")
        return {"read_span_ms": (read_end - read_start) / 1e6,
                "discovery_span_ms": (read_start - discovery) / 1e6,
                "ownership_recheck_span_ms": (time.monotonic_ns() - read_end) / 1e6,
                "processes": rows, "physical_footprint_bytes": sum(row["physical_footprint_bytes"] for row in rows),
                "resident_bytes": sum(row["resident_bytes"] for row in rows)}


class Sampler:
    def __init__(self, footprints):
        self.footprints = footprints
        self.phase = "idle"
        self.begin = time.monotonic_ns()
        self.rows = []
        self.failure = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.collect, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, kind, *_error):
        self.stop.set()
        self.thread.join()
        if self.failure is not None and kind is None:
            raise RuntimeError("native application attribution failed") from self.failure

    def collect(self):
        try:
            while not self.stop.is_set():
                phase = self.phase
                row = self.footprints.sample()
                self.rows.append({"phase": phase, "time_ms": (time.monotonic_ns() - self.begin) / 1e6, **row})
                self.stop.wait(.1)
        except Exception as error:
            self.failure = error
            self.stop.set()

    def metrics(self, phase):
        rows = [row for row in self.rows if row["phase"] == phase]
        require(rows, "no native samples for " + phase)
        peak = max(rows, key=lambda row: row["physical_footprint_bytes"])
        cpu = {}
        for row in rows:
            for process in row["processes"]:
                cpu.setdefault((process["pid"], process["born"]), []).append(process["cpu_seconds"])
        return {"samples": len(rows), "peak_physical_footprint_bytes": peak["physical_footprint_bytes"],
                "median_physical_footprint_bytes": statistics.median(row["physical_footprint_bytes"] for row in rows),
                "peak_resident_bytes": max(row["resident_bytes"] for row in rows), "peak_sample": peak,
                "maximum_read_span_ms": max(row["read_span_ms"] for row in rows),
                "sampled_cpu_seconds": sum(max(times) - min(times) for times in cpu.values())}


def read_trace(path):
    if not path.exists():
        return []
    raw = path.read_bytes()
    complete = raw[:raw.rfind(b"\n") + 1]
    return [json.loads(line) for line in complete.splitlines()]


def wait_event(process, trace, event, predicate=lambda _row: True):
    stop = time.monotonic() + 20
    while time.monotonic() < stop:
        rows = read_trace(trace)
        errors = [row for row in rows if row["event"] in {"native_error", "api_error"}]
        require(not errors, "the native window reported an error: " + str(errors))
        found = next((row for row in reversed(rows) if row["event"] == event and predicate(row)), None)
        if found:
            return found
        require(process.poll() is None, "the native window exited before " + event)
        time.sleep(.025)
    raise RuntimeError("the native window did not report " + event)


def command(process, operation, **fields):
    request = secrets.token_hex(8)
    process.stdin.write(json.dumps({"op": operation, "request": request, **fields}) + "\n")
    process.stdin.flush()
    return request


def inspect_window(process, trace, helper):
    request = command(process, "inspect")
    row = wait_event(process, trace, "native_snapshot", lambda value: value["request"] == request)
    require(row["pid"] == process.pid and row["visible"] and row["state"] == "normal" and row["toolkit"] == "aqua",
            "the toolkit did not retain its native visible window")
    probe = subprocess.run([str(helper), str(process.pid)], capture_output=True, text=True, timeout=5)
    require(probe.returncode == 0, "CoreGraphics did not find exactly one on-screen Providers window: " + probe.stdout)
    native = json.loads(probe.stdout)
    require(native["pid"] == process.pid and len(native["visible_windows"]) == 1, "the native window has another owner")
    return {"toolkit": row, "coregraphics": native}


def stream_request(bench, base, model, gate=None):
    if gate is not None:
        gate.wait(timeout=30)
    body = json.dumps({"model": model, "stream": True,
                       "messages": [{"role": "user", "content": "synthetic performance fixture"}]}).encode()
    request = urllib.request.Request(base + "/v1/chat/completions", body, {"Content-Type": "application/json"})
    start = time.monotonic()
    content = sha256()
    events = finish = done = 0
    with bench.OPENER.open(request, timeout=120) as response:
        require(response.status == 200 and response.headers.get_content_type() == "text/event-stream", "expected a real plugin SSE")
        buffer = response.read(1)
        first = time.monotonic()
        while True:
            part = response.read(16384)
            buffer += part
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                line = line.removesuffix(b"\r")
                if not line or line.startswith(b":"):
                    continue
                require(line.startswith(b"data:"), "the plugin response contains a non-SSE line")
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    require(done == 0 and finish == 1 and events == bench.EVENTS, "the stream ended early or twice")
                    done += 1
                    continue
                require(done == 0, "a plugin event arrived after DONE")
                item = json.loads(payload)
                require("error" not in item, "the plugin returned an SSE error")
                for choice in item.get("choices", []):
                    text = choice.get("delta", {}).get("content", "")
                    if text:
                        require(finish == 0 and text == bench.TEXT, "plugin content changed or arrived after the end")
                        events += 1
                        content.update(text.encode())
                    if choice.get("finish_reason") is not None:
                        require(choice["finish_reason"] == "stop" and finish == 0 and events == bench.EVENTS,
                                "the stream finish event changed")
                        finish += 1
            if not part:
                break
            time.sleep(.005)
    require(not buffer and events == bench.EVENTS and finish == done == 1 and content.hexdigest() == bench.EXPECTED_HASH,
            "the plugin stream did not preserve its full text and one end")
    return {"first_byte_ms": (first - start) * 1000, "total_ms": (time.monotonic() - start) * 1000,
            "content_events": events, "finish_events": finish, "done_events": done, "text_sha256": content.hexdigest()}


def vendor_counts(vendor, reset=False):
    with vendor.account_lock:
        counts = vendor.account_requests.copy()
        if reset:
            vendor.account_requests.clear()
        return counts


def stop_ui(process):
    if process is None or process.poll() is not None:
        return
    try:
        command(process, "close")
        process.stdin.close()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=5)
        raise RuntimeError("the fixture window required forced shutdown")
    require(process.returncode == 0, "the native window did not exit normally")


def stop_gateway(process, log_path):
    if process is None:
        return
    if process.stdin and not process.stdin.closed:
        process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
        raise RuntimeError("the Rust fixture required forced shutdown")
    require(process.returncode == 0, "the Rust fixture did not exit normally")
    require(re.search(r"fixture Bun pid=\d+ exited=true forced=false", log_path.read_text(encoding="utf-8")),
            "the Rust fixture did not report graceful exit of the actual Bun host")


def stop_owned_bun(reader):
    live = []
    for pid, born in reader.bun_identities.items():
        try:
            if reader.one(pid)["born"] == born:
                live.append(pid)
        except OSError as error:
            if error.errno != 3:  # ESRCH
                raise
        except RuntimeError:
            continue
    reader.stop_bun()
    require(not live, "the actual Bun process required forced cleanup")


def run_one(args, trial, dependencies, helper, cpu_clock, *, adapter=None, mode="stock"):
    bench, contract, compound, native = dependencies
    require((adapter is None and mode == "stock") or (adapter is not None and mode in ("raw", "indexed")),
            "the selected catalog mode has no matching adapter")
    out = args.out / (f"{trial:02d}-{mode}" if adapter is not None else f"{trial:02d}")
    out.mkdir()
    trace = out / "tk-events.jsonl"
    uploads = out / "uploads.txt"
    gateway_log = out / "gateway.log"
    state = {"passed": False, "trial": trial, "concurrency": 30, "catalog_mode": mode,
             "profile_seed": "isolated Go-format synthetic rows"}
    key = nonce = ""
    vendor = bench.ThreadingHTTPServer(("127.0.0.1", 0), bench.Vendor)
    vendor.daemon_threads = True
    vendor.account_lock = threading.Lock()
    vendor.account_requests = {}
    vendor_thread = threading.Thread(target=vendor.serve_forever, daemon=True)
    vendor_thread.start()
    gateway = app = None
    cleanup = native.Reader()
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temporary:
            home = Path(temporary).resolve()
            env = bench.environment(home)
            acceptance_start = adapter.configure(home, mode) if adapter is not None else None
            env.pop("MAGPIE_NO_STATS", None)
            config = home / "config/magpie"
            config.mkdir(parents=True)
            save(config / "settings.json", {"noStats": False})
            save(config / "plugins.json", {"plugins": [{"spec": str(path)} for path in (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)]})
            keys = dict(zip(("fakeco", "fakeco#second", "fakeco#third", "lite-fixture-alt"), (*bench.FAKE_KEYS, bench.ALT_KEY)))
            save(config / "plugin-auth.json", {slot: {"type": "api", "key": key} for slot, key in keys.items()})
            seed = compound.seed_logins(config)
            untouched = {path: path.read_bytes() for path in (config / "settings.json", config / "plugins.json", config / "plugin-auth.json")}
            key, nonce = (secrets.token_hex(16) for _ in range(2))
            address = bench.free_address()
            base = "http://" + address
            origin = f"http://127.0.0.1:{vendor.server_port}"
            env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(adapter.launcher if adapter is not None else args.bun),
                       FAKE_BASE=origin + "/v1", FAKE_API=origin + "/v1",
                       MAGPIE_DRAIN="0", MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_PARENT_PIPE="1",
                       MAGPIE_LITE_RUST_CATALOG=str(args.catalog), MAGPIE_LITE_NATIVE_UPLOAD="socket",
                       MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(uploads), MAGPIE_LITE_RUST_ROSTER_KEY=key,
                       MAGPIE_LITE_RUST_ROSTER_NONCE=nonce, MAGPIE_LITE_RUST_PERSIST_ACCOUNTS="1",
                       HTTP_PROXY=origin, HTTPS_PROXY=origin, http_proxy=origin, https_proxy=origin,
                       NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
            with gateway_log.open("w", encoding="utf-8") as gateway_output, (out / "tk.log").open("w", encoding="utf-8") as ui_output:
                start = time.monotonic()
                gateway = subprocess.Popen([str(args.binary), "serve"], env=env, stdin=subprocess.PIPE,
                                           stdout=gateway_output, stderr=gateway_output)
                try:
                    models = bench.ready(gateway, base, MODELS)
                    bun_children = cleanup.bun_children(gateway.pid, args.bun)
                    require(len(bun_children) == 1, "readiness did not have one actual Bun child")
                    cleanup.bun_identities[bun_children[0]] = cleanup.one(bun_children[0])["born"]
                    api = contract.WebAPI(address)
                    api.read("/?k=" + key)
                    initial = contract.providers(api.call("/api/providers?wait=1"))
                    require(set(initial) == set(PROVIDERS), "the native trial loaded different providers")
                    before = {provider: contract.row_state(row) for provider, row in initial.items()}
                    require([(len(before[p]["logins"]), len(before[p]["models"])) for p in PROVIDERS] == [(3, 3), (1, 1)],
                            "the original Bun account or model counts changed")
                    require(all(before[p]["account"] == "API key …-key" and before[p]["ready"] for p in PROVIDERS),
                            "the profile did not start with each main credential")
                    ui_home = home / "ui"
                    ui_env = bench.environment(ui_home)
                    ui_env.update(MAGPIE_LITE_REPO=str(args.repo), CFFIXED_USER_HOME=str(ui_home),
                                  PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
                    app = subprocess.Popen([str(args.ui_python), "-B", str(HERE / "window.py"), "--repo", str(args.repo), "--trace", str(trace)],
                                           env=ui_env, stdin=subprocess.PIPE, text=True, stdout=ui_output, stderr=ui_output)
                    app.stdin.write(json.dumps({"address": address, "key": key}) + "\n")
                    app.stdin.flush()
                    ready = wait_event(app, trace, "ready", lambda row: row["visible"])
                    require(set(ready["rows"]) == set(PROVIDERS) and ready["active"] == before["fakeco"]["account"],
                            "the actual window did not show the same account roster")
                    state["window_ready_ms"] = (time.monotonic() - start) * 1000
                    state["visible_before_load"] = inspect_window(app, trace, helper)
                    state["warmup"] = [stream_request(bench, base, model) for model in models]
                    require(vendor_counts(vendor, reset=True) == {bench.FAKE_KEYS[0]: 1, bench.ALT_KEY: 1}, "the warmup used other credentials")
                    footprints = Footprints(native, {"rust": gateway.pid, "tk_python": app.pid},
                                            {"rust": args.binary, "tk_python": args.ui_runtime, "bun": args.bun}, cpu_clock)
                    state["root_identities"] = footprints.root_images
                    sampler = Sampler(footprints)
                    try:
                        with sampler:
                            time.sleep(2)
                            sampler.phase = "load"
                            gate = threading.Barrier(30)
                            with ThreadPoolExecutor(max_workers=30) as pool:
                                futures = [pool.submit(stream_request, bench, base, models[i % 2], gate) for i in range(30)]
                                state["load_flows"] = [future.result() for future in futures]
                            sampler.phase = "rest"
                    finally:
                        save(out / "samples.json", sampler.rows)
                        if sampler.failure is not None:
                            state["sampling_failure"] = {"type": type(sampler.failure).__name__,
                                                         "message": str(sampler.failure)}
                    state["memory"] = {phase: sampler.metrics(phase) for phase in ("idle", "load")}
                    counts = vendor_counts(vendor, reset=True)
                    require(counts == {bench.FAKE_KEYS[0]: 15, bench.ALT_KEY: 15}, "the 30 requests used different provider credentials")
                    state["load_accounts"] = counts
                    state["visible_after_load"] = inspect_window(app, trace, helper)
                    target = "API key …cond"
                    request = command(app, "switch", user=target)
                    wait_event(app, trace, "toolkit_input", lambda row: row["request"] == request)
                    switched = wait_event(app, trace, "switched", lambda row: row["user"] == target)
                    current = {provider: contract.row_state(row) for provider, row in contract.providers(api.call("/api/providers?wait=1")).items()}
                    require(current["fakeco"]["account"] == target and current["lite-fixture-alt"] == before["lite-fixture-alt"],
                            "independent API state did not confirm exactly the native account switch")
                    state["post_switch_flow"] = stream_request(bench, base, models[0])
                    require(vendor_counts(vendor) == {bench.FAKE_KEYS[1]: 1}, "the native switch did not change the real Bun request credential")
                    persisted = json.loads((config / "logins.json").read_bytes())
                    active = [row["home"] for row in persisted if row["agent"] == "plugin:fakeco" and row.get("first")]
                    require(active == ["fakeco#second"] and (config / "logins.json.bak").read_bytes() == seed,
                            "the account choice or previous generation was not saved")
                    require(all(path.read_bytes() == original for path, original in untouched.items()), "another profile document changed")
                    events = uploads.read_text().splitlines()
                    require(len(events) == 66 and events.count("opened") == events.count("complete") == 33,
                            "one or more original socket uploads did not complete")
                    state["uploads"] = {"opened": 33, "complete": 33}
                    state["switch"] = {"toolkit_event": switched, "actual_slot": "fakeco#second", "backup_verified": True}
                    state["visible_after_switch"] = inspect_window(app, trace, helper)
                    if adapter is not None:
                        state["index_acceptance"] = adapter.acceptance(mode, acceptance_start, sampler.rows)
                        save(out / "index-acceptance.json", state["index_acceptance"])
                finally:
                    try:
                        stop_ui(app)
                    finally:
                        try:
                            stop_gateway(gateway, gateway_log)
                        finally:
                            stop_owned_bun(cleanup)
            state["passed"] = True
    except Exception as error:
        message = f"{type(error).__name__}: {error}"
        for secret in (key, nonce):
            if secret:
                message = message.replace(secret, "[fixture token]")
        state["error"] = message
        raise
    finally:
        vendor.shutdown()
        vendor.server_close()
        vendor_thread.join()
        save(out / "result.json", state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "binary", "bun", "catalog", "gateway-source", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--bun-sha256", required=True)
    parser.add_argument("--ui-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--catalog-pair", action="store_true", help="opt in to interleaved raw/indexed trials on one adapted host")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("run this fixture on a native macOS desktop as its ordinary user")
    if not 1 <= args.trials <= 10:
        parser.error("use one through ten independent native trials")
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve(strict=name != "out"))
    require(not args.out.exists(), "use a new output directory for each independent run")
    provenance = verify_sources(args)
    args.ui_runtime, ui_interpreter = resolve_ui_runtime(args.ui_python)
    args.out.mkdir(parents=True)
    os.environ["MAGPIE_LITE_REPO"] = str(args.repo)
    sys.path.insert(0, str(args.repo / "build/lite"))
    sys.path.insert(0, str(args.repo / "build/lite/experiments/native-provider-roster/lite-native-provider-contract"))
    import benchmark as bench
    import provider_contract as contract
    compound = load("portable_account_seed", args.repo / "build/lite/experiments/rust-portable-combined/smoke.py")
    native = load("original_macos_footprint", args.repo / "build/lite/experiments/macos-footprint/compare.py")
    helper = args.out / "native-window-visible"
    subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-Wall", "-Wextra", "-Werror",
                    "-framework", "Foundation", "-framework", "CoreGraphics", str(HERE / "window-visible.m"), "-o", str(helper)],
                   check=True, timeout=30)
    report = {"complete": False, "platform": platform.platform(), "architecture": platform.machine(),
              "scope": "native Aqua Providers window plus every Rust/Bun/UI descendant",
              "measurement": "sum of proc_pid_rusage physical footprint charges; resident bytes separately",
              "window_input": "actual ttk selection event and button invoke, independent CoreGraphics visibility",
              "catalog_mode": "paired raw/indexed" if args.catalog_pair else "stock complete catalog",
              "concurrency": 30, "bytes_per_stream": 4 * 1024 * 1024,
              "reference_budget_bytes": 100_000_000,
              "provenance": provenance, "ui_python_sha256": digest(args.ui_python), "runs": []}
    report["ui_interpreter"] = ui_interpreter
    try:
        cpu_module = load("native_cpu_units", HERE / "cpu_time.py")
        cpu_clock = cpu_module.Clock(native)
        report["cpu_calibration"] = cpu_clock.calibrate()
        report["cpu_source_reference"] = json.loads((HERE / "cpu-time-sources.json").read_bytes())
        require(report["cpu_calibration"]["valid"], "Mach CPU units did not agree with process_time_ns and getrusage")
        adapter = None
        if args.catalog_pair:
            adapter = load("native_catalog_pair", HERE / "catalog_pair.py").Adapter(args, bench.environment)
            report["catalog_adapter"] = adapter.provenance
        for trial in range(1, args.trials + 1):
            modes = ("raw", "indexed") if adapter is not None else ("stock",)
            for mode in modes if trial % 2 else reversed(modes):
                state = run_one(args, trial, (bench, contract, compound, native), helper, cpu_clock, adapter=adapter, mode=mode)
                footprint = state["memory"]["load"]["peak_physical_footprint_bytes"]
                result = f"{trial:02d}-{mode}/result.json" if adapter is not None else f"{trial:02d}/result.json"
                report["runs"].append({"trial": trial, "mode": mode, "result": result, "peak_physical_footprint_bytes": footprint})
                print(f"trial {trial} {mode} Aqua + Rust/Bun footprint {footprint / 1e6:.2f} MB", flush=True)
        grouped = {}
        for mode in modes:
            rows = [row for row in report["runs"] if row["mode"] == mode]
            flows = [flow for row in rows for flow in json.loads((args.out / row["result"]).read_bytes())["load_flows"]]
            middle = statistics.median(row["peak_physical_footprint_bytes"] for row in rows)
            maximum = max(row["peak_physical_footprint_bytes"] for row in rows)
            grouped[mode] = {"median_peak_physical_footprint_bytes": middle, "maximum_peak_physical_footprint_bytes": maximum,
                             "median_at_or_below_reference": middle <= report["reference_budget_bytes"],
                             "maximum_at_or_below_reference": maximum <= report["reference_budget_bytes"],
                             "verified_streams": len(flows),
                             "p95_first_byte_ms": sorted(flow["first_byte_ms"] for flow in flows)[ceil(.95 * len(flows)) - 1],
                             "p95_total_ms": sorted(flow["total_ms"] for flow in flows)[ceil(.95 * len(flows)) - 1]}
        if adapter is None:
            report.update(grouped["stock"])
        else:
            report["catalog_metrics"] = grouped
            report["verified_streams"] = sum(row["verified_streams"] for row in grouped.values())
        report["complete"] = True
    finally:
        save(args.out / "summary.json", report)


if __name__ == "__main__":
    main()
