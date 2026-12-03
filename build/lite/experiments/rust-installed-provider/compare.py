#!/usr/bin/env python3
"""Pair Linux headless pinned-account load on b6 stock Go and Rust socket."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import hashlib
import importlib.util
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys
import threading
import time
import urllib.request

CONCURRENCY = 30
READ_SIZE = 16 << 10
READ_PAUSE = .005
LABEL = "b6 headless installed FakeCo, two Go-origin pinned account IDs"
GO = "362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1"
BUN = "a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c"


def load_contract(path):
    spec = importlib.util.spec_from_file_location("provider_differential", path)
    contract = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = contract
    spec.loader.exec_module(contract)
    return contract


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def ready_reference(path, fixture):
    data = json.loads(path.read_text())
    fixture.require(data["passed"] and data["mode"] == "go" and data["source"] == fixture.COMMIT and
                    data["binary_sha256"] == GO and data["fixture_sha256"] == fixture.FAKE_SHA and
                    data["bun_sha256"] == BUN, "the account reference must come from this stock Go fixture")
    return {account: row["id"] for account, row in data["raw"]["before_accounts"].items()}, fixture.go_login_snapshots(path, data, False)


def events(model, text):
    common = {"id": "fixture-1", "object": "chat.completion.chunk", "created": 1700000000, "model": model}
    content = {**common, "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
    finish = {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    return content, finish


def stream_source(fixture, bench, event_count):
    class Vendor(fixture.Vendor):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            if self.path != fixture.CHAT:
                self.send_error(503, "the local fixture refuses outside services")
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            account = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if account not in fixture.ACCOUNTS or request.get("model") != "fake-1" or request.get("stream") is not True:
                self.send_error(403, "unexpected installed fixture account, model or stream mode")
                return
            vendor_models = (self.headers.get("x-models") or "").split(",")
            record = {"account": account, "model": request["model"], "plugin_model": self.headers.get("x-plugin-model"),
                      "plugin_models": sorted(vendor_models), "message": request["messages"][0]["content"]}
            with self.server.lock:
                self.server.calls.append(record)
            event, finish = events(request["model"], bench.TEXT)
            frame = b"data: " + fixture.encode(event) + b"\n\n"
            tail = b"data: " + fixture.encode(finish) + b"\n\ndata: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(event_count * len(frame) + len(tail)))
            self.end_headers()
            try:
                for _ in range(event_count):
                    self.wfile.write(frame)
                self.wfile.write(tail)
            except (BrokenPipeError, ConnectionResetError):
                pass
    return Vendor


def request(fixture, bench, gateway, pin, message, gate, event_count, expected_sha):
    expected_content, expected_finish = events(fixture.SHARED, bench.TEXT)
    encoded = fixture.encode({"model": fixture.SHARED, "stream": True, "messages": [{"role": "user", "content": message}]})
    req = urllib.request.Request(gateway.origin + fixture.CHAT, data=encoded, headers={
        "Content-Type": "application/json", "X-Magpie-Account": pin,
    })
    gate.wait(timeout=30)
    start = time.monotonic()
    sha = hashlib.sha256()
    wire_sha = hashlib.sha256()
    content_events = finish_events = terminal_events = 0
    with bench.OPENER.open(req, timeout=45) as response:
        fixture.require(response.status == 200 and response.headers.get_content_type() == "text/event-stream",
                        "the installed pinned stream did not start with 200 SSE")
        data = response.read(1)
        first_byte = time.monotonic()
        wire_sha.update(data)
        while True:
            part = response.read(READ_SIZE)
            if not part:
                break
            wire_sha.update(part)
            data += part
            while b"\n" in data:
                line, data = data.split(b"\n", 1)
                line = line.removesuffix(b"\r")
                if not line or line.startswith(b":"):
                    continue
                fixture.require(line.startswith(b"data: ") and terminal_events == 0,
                                "unexpected or trailing SSE data")
                value = line.removeprefix(b"data: ")
                if value == b"[DONE]":
                    fixture.require(content_events == event_count and finish_events == 1,
                                    "the response terminated before all data")
                    terminal_events += 1
                    continue
                item = json.loads(value)
                if item == expected_content:
                    fixture.require(content_events < event_count and finish_events == 0,
                                    "unexpected extra or reordered content event")
                    content_events += 1
                    sha.update(item["choices"][0]["delta"]["content"].encode())
                else:
                    fixture.require(item == expected_finish and finish_events == 0 and content_events == event_count,
                                    "the gateway changed an SSE event")
                    finish_events += 1
            time.sleep(READ_PAUSE)
    actual_sha = sha.hexdigest()
    fixture.require(not data and terminal_events == 1 and actual_sha == expected_sha, "missing valid end or text bytes")
    return {
        "pin": pin, "first_byte_ms": (first_byte - start) * 1000, "total_ms": (time.monotonic() - start) * 1000,
        "text_sha256": actual_sha, "wire_sha256": wire_sha.hexdigest(),
        "content_events": content_events, "finish_events": finish_events, "terminal_events": terminal_events,
    }


def verify_vendor(fixture, calls, expected):
    got = Counter((row["message"], row["account"]) for row in calls)
    fixture.require(got == Counter(expected.items()), "vendor ledger differs from exact pinned calls")
    expected_models = {row.split("/", 1)[1] for row in fixture.expected_models("before")}
    for call in calls:
        scope = {"fake-1"} if call["account"] == "few" else expected_models
        fixture.require(call["model"] == call["plugin_model"] == "fake-1" and set(call["plugin_models"]) == scope,
                        "the plugin saw a wrong or another account's model scope")
    return dict(Counter(row["account"] for row in calls))


def verify_tree(fixture, sampler, bun_path):
    child_ids = set()
    root_ids = set()
    for row in sampler.rows:
        if row["stage"] not in ("idle", "load"):
            continue
        roots = [proc for proc in row["processes"] if proc["pid"] == sampler.pid]
        children = [proc for proc in row["processes"] if proc["pid"] != sampler.pid]
        fixture.require(len(roots) == len(children) == 1 and children[0]["name"] == "bun",
                        "expected one live gateway and one Bun in each headless sample")
        root_ids.add((roots[0]["pid"], roots[0]["born"]))
        child_ids.add((children[0]["pid"], children[0]["born"]))
    fixture.require(len(root_ids) == len(child_ids) == 1, "the gateway or plugin host changed during measurement")
    identity = Path(f"/proc/{next(iter(child_ids))[0]}/exe").stat()
    bun = bun_path.stat()
    fixture.require((identity.st_dev, identity.st_ino) == (bun.st_dev, bun.st_ino), "measured a different Bun executable")


def run_case(args, fixture, bench, mode, directory, ids, snapshots, event_count):
    transport = "socket" if mode == "rust" else "framed"
    options = argparse.Namespace(repo=args.repo, binary=getattr(args, mode), bun=args.bun, catalog=args.catalog,
                                 host=args.host if mode == "rust" else None,
                                 out=directory, mode=mode, transport=transport)
    directory.mkdir()
    result = {"mode": mode, "transport": transport, "passed": False}
    digest = hashlib.sha256(bench.TEXT.encode() * event_count).hexdigest()
    try:
        with fixture.local_vendor(handler=stream_source(fixture, bench, event_count)) as (source, origin):
            with fixture.launch_installed(options, origin, result, snapshots) as session:
                fixture.wait_models(session.process, session.gateway, "before")
                mapping = fixture.account_map(session.gateway.json(fixture.ACCOUNT_ROUTE))
                pins = {account: row["pin"] for account, row in mapping.items()}
                fixture.require(all(row["on"] and row["id"] == ids[key] and row["pin"] == fixture.PROVIDER + "/" + ids[key]
                                    for key, row in mapping.items()), "the candidate did not expose the original live Go pins")
                accounts = tuple(sorted(ids))
                fixture.require(len(accounts) == 2, "the load requires two pinned accounts")
                gate = threading.Barrier(CONCURRENCY)
                expected = {f"synthetic b6 request {i}": accounts[i % 2] for i in range(CONCURRENCY)}
                sampler = bench.Sampler(session.process.pid)
                try:
                    sampler.stage = "idle"
                    time.sleep(2)
                    sampler.stage = "load"
                    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
                        pending = [pool.submit(request, fixture, bench, session.gateway, pins[account], message,
                                               gate, event_count, digest) for message, account in expected.items()]
                        flows = [future.result() for future in pending]
                    sampler.stage = "rest"
                finally:
                    sampler.finish()
                    save(directory / "samples.json", sampler.rows)
                verify_tree(fixture, sampler, args.bun)
                with source.lock:
                    calls = list(source.calls)
                result["vendor_calls"] = calls
                result["vendor_counts"] = verify_vendor(fixture, calls, expected)
                result["pins"] = pins
                result["flows"] = flows
                result["memory"] = {stage: sampler.metrics(stage) for stage in ("idle", "load")}
                result["uploads"] = fixture.verify_upload_events(session.upload_report, transport, CONCURRENCY)
        result["passed"] = True
    finally:
        save(directory / "load.json", result)
    return result


def metrics(rows):
    peaks = [row["memory"]["load"]["peak_pss_bytes"] / 2**20 for row in rows]
    flows = [flow for row in rows for flow in row["flows"]]
    def p95(field):
        return sorted(flow[field] for flow in flows)[ceil(.95 * len(flows)) - 1]
    return {"streams": len(flows), "peaks_mib": peaks,
            "median_peak_mib": median(peaks), "max_peak_mib": max(peaks),
            "cpu_median_s": median(row["memory"]["load"]["sampled_cpu_s"] for row in rows),
            "p95_first_byte_ms": p95("first_byte_ms"), "p95_total_ms": p95("total_ms")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "contract", "reference", "go", "rust", "bun", "catalog", "host", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--rust-sha256", required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--smoke", action="store_true", help="still use both pins at 30, with small fixture responses")
    args = parser.parse_args()
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.resolve(strict=key != "out"))
    args.out.mkdir(parents=True)
    sys.path.insert(0, str(args.repo / "build/lite"))
    import benchmark as bench
    fixture = load_contract(args.contract)
    ids, snapshots = ready_reference(args.reference, fixture)
    event_count = 8 if args.smoke else bench.EVENTS
    provenance = {k: fixture.sha(getattr(args, k)) for k in ("go", "rust", "bun", "catalog", "host", "contract", "reference")}
    fixture.require(provenance["go"] == GO and provenance["rust"] == args.rust_sha256 and provenance["bun"] == BUN,
                    "unexpected b6 comparison binary or Bun")
    fixture.require(args.trials > 0 and args.trials <= 10, "use one through ten alternating pairs")
    grouped = {"go": [], "rust": []}
    summary = {"complete": False, "scope": LABEL, "source": fixture.COMMIT, "sha256": provenance,
               "concurrency": CONCURRENCY, "content_bytes_per_stream": len(bench.TEXT.encode()) * event_count,
               "content_events_per_stream": event_count, "read_pause_seconds": READ_PAUSE,
               "read_chunk_bytes": READ_SIZE, "go_account_ids": ids, "runs": []}
    try:
        for trial in range(1, (1 if args.smoke else args.trials) + 1):
            for mode in tuple(grouped) if trial % 2 else reversed(tuple(grouped)):
                path = args.out / f"{trial:02d}-{mode}"
                row = run_case(args, fixture, bench, mode, path, ids, snapshots, event_count)
                grouped[mode].append(row)
                summary["runs"].append({"trial": trial, "mode": mode, "file": f"{path.name}/load.json"})
                print(f"pair {trial} {mode} headless PSS {row['memory']['load']['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        summary["metrics"] = {mode: metrics(rows) for mode, rows in grouped.items()}
        summary["complete"] = True
    finally:
        save(args.out / "summary.json", summary)


if __name__ == "__main__":
    main()
