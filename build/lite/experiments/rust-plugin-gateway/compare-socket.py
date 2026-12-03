#!/usr/bin/env python3
"""Pair the same Rust gateway and Bun script with framed and socket bodies."""
import argparse
import json
from pathlib import Path
import statistics
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("repo", "binary", "bun", "catalog", "socket-host", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--first-trial", type=int, default=1)
    parser.add_argument("--smol-bun", type=Path, help="Compare Bun launchers using the same socket transport")
    args = parser.parse_args()
    if min(args.trials, args.first_trial) < 1 or sys.platform != "linux":
        parser.error("requires Linux and positive trial counts")
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    original_environment, original_sampler = bench.environment, bench.Sampler

    class SameSampleRoles(original_sampler):
        def metrics(self, stage):
            result = super().metrics(stage)
            peak = result["peak_pss_bytes"]
            procs = next(r["processes"] for r in self.rows if r["stage"] == stage and r["processes"]
                         and sum(p["pss_bytes"] for p in r["processes"]) == peak)
            roles = {("rust" if p["pid"] == self.pid else p["name"]): p["pss_bytes"] for p in procs}
            if len(procs) != 2 or set(roles) != {"rust", "bun"}:
                raise RuntimeError(f"expected Rust and Bun in same-sample tree peak, measured {roles}")
            result["pss_bytes_by_role_at_total_pss_peak"] = roles
            return result

    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    binary, bun, catalog, host = (p.resolve(strict=True) for p in (args.binary, args.bun, args.catalog, args.socket_host))
    result = {"complete": False, "workload": "same two original Bun fixtures, 30 concurrent 4 MiB SSE, 5 ms per 16 KiB",
              "account_policy": "all four fixture accounts loaded, first actual listed account used for each provider",
              "binary_sha256": bench.digest_file(binary), "binary_bytes": binary.stat().st_size,
              "bun_sha256": bench.digest_file(bun), "catalog_sha256": bench.digest_file(catalog),
              "socket_bun_host_sha256": bench.digest_file(host), "runs": []}
    variants = ("framed", "socket")
    if args.smol_bun:
        smol = args.smol_bun.resolve(strict=True)
        result["smol_launcher_sha256"] = bench.digest_file(smol)
        variants = ("default", "smol")
    bench.Sampler = SameSampleRoles
    try:
        for trial in range(args.first_trial, args.first_trial + args.trials):
            modes = variants if trial % 2 else variants[::-1]
            for mode in modes:
                report = args.out / f"uploads-{mode}-{trial}.txt"

                def environment(home):
                    env = original_environment(home)
                    env.update(MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_CATALOG=str(catalog),
                               MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(report))
                    if mode != "framed":
                        env["MAGPIE_LITE_NATIVE_UPLOAD"] = "socket"
                    return env

                bench.environment = environment
                print(f"Measuring Rust {mode}, trial {trial}", flush=True)
                row = bench.run(binary, smol if mode == "smol" else bun, concurrency=30, pause=.005, mixed_plugins=True)
                expected_accounts = {bench.FAKE_KEYS[0]: 15, bench.ALT_KEY: 15}
                if row["synthetic_account_requests"] != expected_accounts or not row["all_streams_verified"]:
                    raise RuntimeError("the fixture did not use both primary provider accounts or failed a body checksum")
                events = report.read_text().splitlines() if report.exists() else []
                n = 0 if mode == "framed" else 32
                if len(events) != 2 * n or events.count("opened") != n or events.count("complete") != n:
                    raise RuntimeError(f"wanted {n} complete uploads in {mode}, measured {events}")
                result["runs"].append({"variant": mode, "trial": trial, "uploads": n, **row})
                print(f"{mode} peak PSS {row['load']['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        for mode in variants:
            runs = [r for r in result["runs"] if r["variant"] == mode]
            result[mode + "_median_peak_pss_bytes"] = statistics.median(r["load"]["peak_pss_bytes"] for r in runs)
        result["complete"] = True
    except Exception as why:
        result["error"] = str(why)
        raise
    finally:
        bench.environment, bench.Sampler = original_environment, original_sampler
        (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
