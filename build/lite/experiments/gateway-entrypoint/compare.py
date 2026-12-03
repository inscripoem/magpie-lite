#!/usr/bin/env python3
"""Reuse Magpie Lite's real two-plugin fixture for the three entrypoints."""

import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--handler", type=Path, required=True)
    parser.add_argument("--listener", type=Path)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--first-trial", type=int, default=1)
    parser.add_argument("--settle-seconds", type=int, default=0)
    parser.add_argument("--heap-dir", type=Path)
    parser.add_argument("--body-overlay-mode", choices=("iterator", "native"))
    args = parser.parse_args()
    if sys.platform != "linux" or min(args.trials, args.first_trial) < 1 or args.settle_seconds < 0:
        parser.error("Linux /proc and positive trial counts are required")
    sys.path.insert(0, str(args.repo.resolve(strict=True) / "build/lite"))
    import benchmark as bench

    binaries = {name: path.resolve(strict=True) for name, path in
                (("stock", args.stock), ("listener", args.listener), ("handler", args.handler)) if path}
    bun = args.bun.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    result = {
        "complete": False,
        "workload": "Linux headless gateway, real mixed Bun provider plugins, 30 concurrent 4 MiB SSE responses",
        "pause_per_16k_ms": 5,
        "body_overlay_mode": args.body_overlay_mode,
        "fixture_sha256": {path.name: bench.digest_file(path) for path in (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)},
        "bun_sha256": bench.digest_file(bun),
        "binaries": {k: {"sha256": bench.digest_file(v), "bytes": v.stat().st_size} for k, v in binaries.items()},
        "runs": [],
    }
    original_environment, original_sampler = bench.environment, bench.Sampler

    class PeakRoleSampler(original_sampler):
        def metrics(self, stage):
            values = super().metrics(stage)
            peak = values["peak_pss_bytes"]
            sample = next(row["processes"] for row in self.rows
                          if row["stage"] == stage and row["processes"] and
                          sum(p["pss_bytes"] for p in row["processes"]) == peak)
            parts = {}
            for process in sample:
                role = "gateway" if process["pid"] == self.pid else process["name"]
                parts[role] = parts.get(role, 0) + process["pss_bytes"]
            if "gateway" not in parts or not any(r == "bun" or r.startswith("bun-") for r in parts):
                raise RuntimeError(f"both gateway and Bun must be measured at the {stage} PSS peak")
            values["pss_bytes_by_role_at_total_pss_peak"] = parts
            return values

    bench.Sampler = PeakRoleSampler
    try:
        for n in range(args.first_trial - 1, args.first_trial - 1 + args.trials):
            names = list(binaries)
            # Every variant occupies each position once when three are
            # present. With two, the order alternates trial by trial.
            order = names[n % len(names):] + names[:n % len(names)]
            for name in order:
                label = f"{name}-30-{n + 1}"
                activity = args.out / f"{label}-native-upload.txt"

                def environment(home):
                    env = original_environment(home)
                    if args.body_overlay_mode:
                        env["MAGPIE_LITE_NATIVE_UPLOAD"] = "iterator" if args.body_overlay_mode == "iterator" else "1"
                        env["MAGPIE_LITE_NATIVE_UPLOAD_REPORT"] = str(activity)
                    return env

                bench.environment = environment
                heap = args.heap_dir / f"{label}.heap.pb.gz" if args.heap_dir else None
                print(f"Measuring {label}", flush=True)
                sample = bench.run(binaries[name], bun, concurrency=30, pause=.005,
                                   mixed_plugins=True, settle_seconds=args.settle_seconds, heap_path=heap)
                if args.body_overlay_mode:
                    events = activity.read_text().splitlines()
                    if len(events) != 64 or events.count("opened") != 32 or events.count("complete") != 32:
                        raise RuntimeError(f"{label} did not verify all 30 measured and 2 warmup transports")
                result["runs"].append({"variant": name, "trial": n + 1, **sample})
                print(f"{label} peak PSS {sample['load']['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        result["complete"] = True
    except Exception as error:
        result["error"] = str(error)
        raise
    finally:
        bench.environment, bench.Sampler = original_environment, original_sampler
        (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
