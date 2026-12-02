#!/usr/bin/env python3
"""Compare real gateway + Bun process trees against the same local plugin/vendor.

Linux /proc provides RSS, PSS and CPU time. This measures the headless
gateway profile; it makes no claim about a desktop webview's footprint.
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

from sandbox import ROOT, environment

TEXT = "0123456789abcdef" * 256
EVENTS = 1024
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


def ready(process, base):
    end = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < end:
        try:
            with OPENER.open(base + "/v1/models", timeout=1) as response:
                models = json.load(response)["data"]
            found = next((m["id"] for m in models if m["id"].endswith("/fake-1")), None)
            if found:
                return found
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.1)
    raise RuntimeError(f"gateway/plugin not ready (exit={process.poll()})")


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


def run(binary, bun, concurrency, pause, heap_path=None, no_stats=False, settle_seconds=0):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    upstream = f"http://127.0.0.1:{server.server_port}"
    sampler = process = None
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
            home = Path(temp)
            e = environment(home)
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
            (d / "plugins.json").write_text(json.dumps({"plugins": [{
                "spec": str(ROOT / "internal/plugin/testdata/fake/index.js")}]}))
            (d / "plugin-auth.json").write_text(json.dumps({
                "fakeco" + suffix: {"type": "api", "key": "synthetic-key" + suffix}
                for suffix in ("", "#second", "#third")}))
            with (home / "gateway.log").open("w+") as log:
                start = time.monotonic()
                process = subprocess.Popen([str(binary), "serve"], env=e, stdout=log, stderr=log)
                sampler = Sampler(process.pid)
                try:
                    base = "http://" + address
                    model = ready(process, base)
                    startup = time.monotonic() - start
                    sampler.stage = "warmup"
                    request(base, model)
                    sampler.stage = "idle"
                    time.sleep(2)
                    sampler.stage = "load"
                    barrier = threading.Barrier(concurrency)
                    with ThreadPoolExecutor(max_workers=concurrency) as pool:
                        futures = [pool.submit(request, base, model, barrier, pause) for _ in range(concurrency)]
                        latencies = [f.result() for f in futures]
                    sampler.stage = "rest"
                    result = {"concurrency": concurrency, "startup_to_plugin_ready_ms": startup * 1000,
                              "idle": sampler.metrics("idle"), "load": sampler.metrics("load"),
                              "requests": latencies, "all_streams_verified": True}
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
                    if result["load"]["max_processes"] < 2:
                        raise RuntimeError("Bun child was not measured")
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
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("this collector requires Linux /proc; other platforms need native collectors")
    if args.trials < 1 or any(n < 1 for n in args.concurrency) or args.pause_ms < 0 or args.settle_seconds < 0:
        parser.error("trials/concurrency must be positive, pause must be non-negative")
    binaries = {"upstream": args.upstream.resolve(), "lite": args.lite.resolve()}
    runtimes = {"upstream": args.bun.resolve(), "lite": (args.lite_bun or args.bun).resolve()}
    result = {"platform": platform.platform(), "profile": "headless gateway + real upstream Bun plugin host",
              "collected_at_utc": datetime.now(timezone.utc).isoformat(),
              "no_stats_setting": args.no_stats, "telemetry_enabled": False,
              "local_usage_settings": "upstream defaults, unchanged on both variants",
              "post_load_idle_seconds": args.settle_seconds,
              "limits": "No desktop/WebView measurement. RSS sums shared pages; PSS apportions them. CPU is sampled.",
              "python": platform.python_version(), "comparison": args.note,
              "runtimes": {name: {"version": subprocess.check_output([str(p), "--version"], text=True).strip(),
                                   "launcher_sha256": digest_file(p)} for name, p in runtimes.items()},
              "gomaxprocs": 4, "cpu_affinity_count": len(os.sched_getaffinity(0)),
              "fixture_plugin_sha256": digest_file(ROOT / "internal/plugin/testdata/fake/index.js"),
              "content_bytes_per_request": len(TEXT) * EVENTS, "pause_per_16k_ms": args.pause_ms,
              "binaries": {name: {"sha256": digest_file(p), "bytes": p.stat().st_size} for name, p in binaries.items()},
              "runs": []}
    for trial in range(args.trials):
        for concurrency in args.concurrency:
            # Alternate the order to reduce warm-cache and order effects.
            names = list(binaries) if trial % 2 == 0 else list(reversed(binaries))
            for name in names:
                print(f"{name}: trial {trial + 1}, concurrency {concurrency}", flush=True)
                heap_path = args.heap_dir / f"{name}-{concurrency}-{trial + 1}.pb.gz" if args.heap_dir else None
                row = run(binaries[name], runtimes[name], concurrency, args.pause_ms / 1000,
                          heap_path, args.no_stats, args.settle_seconds)
                result["runs"].append({"variant": name, "trial": trial + 1, **row})
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Saved {len(result['runs'])} verified runs to {args.out}")
