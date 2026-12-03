#!/usr/bin/env python3
"""Run the production Bun fixture against three headless builds, one at a time."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("work", type=Path, help="directory containing prepared builds")
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[5, 30])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.trials < 1 or min(args.concurrency) < 2:
        parser.error("each trial uses at least two requests across the two fixture plugins")
    if args.out.exists():
        parser.error("choose a new output path")
    sys.path.insert(0, str(args.root.resolve() / "build/lite"))
    import benchmark

    variants = ["control", "go", "rust"]
    work = args.work.resolve()
    paths = {name: work / f"magpie-{name}" for name in variants}
    bun = args.bun.resolve()
    report = {"scope": "Linux headless Magpie and unchanged Bun host using two fixture provider plugins",
              "pause_per_16k_ms": 5, "bun_version": subprocess.check_output([bun, "--version"], text=True).strip(),
              "bun_sha256": benchmark.digest_file(bun),
              "fixture_sha256": {p.name: benchmark.digest_file(p)
                                 for p in (Path(benchmark.__file__), benchmark.FAKE_PLUGIN, benchmark.SECOND_PLUGIN)},
              "request_payload_and_event_count": {"bytes": len(benchmark.TEXT) * benchmark.EVENTS,
                                                  "events": benchmark.EVENTS},
              "source": json.loads((work / "source.json").read_text()),
              "exec": {name: {"sha256": benchmark.digest_file(p), "bytes": p.stat().st_size}
                       for name, p in paths.items()},
              "runs": []}
    for concurrent in args.concurrency:
        for iteration in range(args.trials):
            start = iteration % len(variants)
            for name in variants[start:] + variants[:start]:
                print(f"{name} with {concurrent} requests, trial {iteration + 1}", flush=True)
                heap = work / f"{name}-{concurrent}-{iteration + 1}.heap.pb.gz"
                result = benchmark.run(paths[name], bun, concurrent, .005, heap_path=heap, mixed_plugins=True)
                report["runs"].append({"variant": name, "trial": iteration + 1, **result})
                args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
