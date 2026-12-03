#!/usr/bin/env python3
"""Pair the stock Go/Bun path with one output-buffer choice in one binary."""
import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
from math import ceil
import os
from pathlib import Path
import statistics
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import benchmark as bench


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def measured(binary, bun, mode, concurrency, out, heap):
    old_environment, old_sampler = bench.environment, bench.Sampler
    current = {}

    def environment(home):
        env = old_environment(home)
        marker = home / ".bare-output.fixture"
        with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write("magpie-lite bare output fixture\n")
        env["MAGPIE_LITE_GO_BARE_OUTPUT"] = mode
        current["home"] = home
        return env

    class ProofSampler(old_sampler):
        def metrics(self, stage):
            result = super().metrics(stage)
            accepted = json.loads((current["home"] / "bare-output.accepted.json").read_bytes())
            if accepted != {"pid": self.pid, "mode": mode}:
                raise ValueError("the sampled Go process did not accept the requested fixture mode")
            result["bare_output_fixture"] = accepted
            if stage == "load":
                images = []
                bun_count = 0
                wanted_go, wanted_bun = binary.stat(), bun.stat()
                pids = sorted({process["pid"] for row in self.rows if row["stage"] == stage
                               for process in row["processes"]})
                for pid in pids:
                    proc_exe = Path(f"/proc/{pid}/exe")
                    stat = proc_exe.stat()
                    identity = (stat.st_dev, stat.st_ino)
                    if pid == self.pid:
                        if identity != (wanted_go.st_dev, wanted_go.st_ino):
                            raise ValueError("the measured Go root is a different executable")
                        role = "gateway"
                    elif identity == (wanted_bun.st_dev, wanted_bun.st_ino):
                        role = "bun"
                        bun_count += 1
                    else:
                        role = "other-counted-child"
                    images.append({"pid": pid, "role": role, "path": str(proc_exe.resolve()),
                                   "device": stat.st_dev, "inode": stat.st_ino})
                if bun_count != 1:
                    raise ValueError("the measured tree did not contain exactly the supplied Bun")
                result["process_images"] = images
            return result

        def finish(self):
            super().finish()
            save(out / "samples.json", self.rows)

    bench.environment, bench.Sampler = environment, ProofSampler
    try:
        result = bench.run(binary, bun, concurrency, .005, heap_path=heap, mixed_plugins=True)
    finally:
        bench.environment, bench.Sampler = old_environment, old_sampler
    save(out / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--concurrency", type=int, choices=(5, 30), default=30)
    parser.add_argument("--heap", action="store_true")
    args = parser.parse_args()
    args.binary, args.bun, args.out = args.binary.resolve(), args.bun.resolve(), args.out.resolve()
    if digest(args.binary) != args.binary_sha256 or args.trials < 1:
        raise SystemExit("binary SHA-256 differs or no trial was requested")
    version = subprocess.check_output([str(args.bun), "--version"], text=True).strip()
    if version != "1.4.2":
        raise SystemExit("the comparison requires Bun 1.4.2")
    args.out.mkdir(parents=True, exist_ok=False)
    report = {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "binary": {"sha256": args.binary_sha256, "bytes": args.binary.stat().st_size},
        "bun": {"sha256": digest(args.bun), "version": version},
        "sources": {str(path.relative_to(bench.ROOT)): digest(path) for path in [
            bench.ROOT / "internal/plugin/host.go", bench.ROOT / "internal/plugin/host.js",
            bench.ROOT / "build/lite/benchmark.py", bench.FAKE_PLUGIN, bench.SECOND_PLUGIN]},
        "workload": {"concurrency": args.concurrency, "text_bytes_per_request": len(bench.TEXT) * bench.EVENTS,
                     "events_per_response": bench.EVENTS, "pause_per_16k_ms": 5,
                     "transport": "stock Go/Bun framed host; no native-upload or socket overlay",
                     "gomaxprocs": 4, "plugins": 2, "credential_slots": 4,
                     "local_usage_settings": "upstream defaults, unchanged on both choices"},
        "runs": [],
    }
    for trial in range(1, args.trials + 1):
        modes = ("control", "reuse") if trial % 2 else ("reuse", "control")
        for mode in modes:
            out = args.out / f"trial-{trial}-{mode}"
            out.mkdir()
            print(f"trial {trial} {mode}, concurrency {args.concurrency}", flush=True)
            heap = out / "post-load.heap.pb.gz" if args.heap else None
            result = measured(args.binary, args.bun, mode, args.concurrency, out, heap)
            report["runs"].append({"trial": trial, "mode": mode, **result})
            save(args.out / "paired.json", report)
    summary = {}
    for mode in ("control", "reuse"):
        rows = [row for row in report["runs"] if row["mode"] == mode]
        requests = [request for row in rows for request in row["requests"]]
        def p95(key):
            values = sorted(request[key] for request in requests)
            return values[ceil(.95 * len(values)) - 1]
        summary[mode] = {"peak_pss_bytes_median": statistics.median(row["load"]["peak_pss_bytes"] for row in rows),
                         "peak_pss_bytes_max": max(row["load"]["peak_pss_bytes"] for row in rows),
                         "sampled_cpu_seconds_median": statistics.median(row["load"]["sampled_cpu_s"] for row in rows),
                         "first_byte_p95_ms": p95("first_byte_ms"), "total_p95_ms": p95("total_ms"),
                         "requests": len(requests), "all_streams_verified": all(row["all_streams_verified"] for row in rows)}
    save(args.out / "summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
