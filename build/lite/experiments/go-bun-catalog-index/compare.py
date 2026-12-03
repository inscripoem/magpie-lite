#!/usr/bin/env python3
"""Pair the existing real Go gateway benchmark with the optional catalog writer."""
import argparse
import json
from pathlib import Path
import statistics as stats
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--bun", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pairs", type=int, default=3)
    p.add_argument("--concurrency", type=int, default=30)
    p.add_argument("--no-stats", action="store_true")
    a = p.parse_args()
    assert a.pairs > 0 and a.concurrency > 1 and a.concurrency % 2 == 0
    a.repo = a.repo.resolve(strict=True)
    a.binary = a.binary.resolve(strict=True)
    a.bun = a.bun.resolve(strict=True)
    a.out = a.out.resolve()
    a.out.mkdir()
    sys.path.insert(0, str(a.repo / "build/lite"))
    import benchmark

    original_env = benchmark.environment
    samplers = []

    class ObservedSampler(benchmark.Sampler):
        def __init__(self, pid):
            super().__init__(pid)
            samplers.append(self)

    benchmark.Sampler = ObservedSampler
    summary = {"complete": False, "binary_sha256": benchmark.digest_file(a.binary),
               "bun_sha256": benchmark.digest_file(a.bun), "concurrency": a.concurrency,
               "no_stats": a.no_stats, "pairs": a.pairs, "runs": []}
    summary_path = a.out / "summary.json"

    def save():
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    try:
        for pair in range(1, a.pairs + 1):
            modes = ("control", "indexed") if pair % 2 else ("indexed", "control")
            for mode in modes:
                trace = a.out / f"{pair:02d}-{mode}-index.jsonl"

                def environment(home):
                    env = original_env(home)
                    env.update(MAGPIE_LITE_CATALOG_INDEXED="1" if mode == "indexed" else "0",
                               MAGPIE_LITE_CATALOG_INDEX_REPORT=str(trace))
                    return env

                benchmark.environment = environment
                samplers.clear()
                measured = benchmark.run(a.binary, a.bun, a.concurrency, .005,
                                         no_stats=a.no_stats, mixed_plugins=True)
                worker, = samplers
                records = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
                load_bun_pids = {p["pid"] for row in worker.rows if row["stage"] == "load" for p in row["processes"]
                                 if p["pid"] != worker.pid and p["name"].startswith("bun")}
                assert len(load_bun_pids) == 1 and measured["all_streams_verified"]
                if mode == "indexed":
                    published = [r for r in records if r["event"] == "go_index_published"]
                    accepted = [r for r in records if r["event"] == "bun_index_accepted"]
                    assert len(published) == len(accepted) == 1 and len(records) == 2
                    writer, = published
                    reader, = accepted
                    assert writer["pid"] == worker.pid and writer["phase"] == "seed"
                    assert writer["source_bytes"] == 6_700_501
                    assert {reader["pid"]} == load_bun_pids and reader["entries"] == 326
                    assert reader["sha256"] == "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"
                else:
                    assert not records
                startup = worker.metrics("startup") if any(
                    r["stage"] == "startup" and r["processes"] for r in worker.rows
                ) else None
                summary["runs"].append({"pair": pair, "mode": mode, "startup": startup,
                                        "catalog_index_trace": records, **measured})
                save()
                print(pair, mode, f"{measured['load']['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        summary["complete"] = True
        summary["peak_median_pss_mib"] = {
            mode: stats.median(r["load"]["peak_pss_bytes"] / 2**20 for r in summary["runs"] if r["mode"] == mode)
            for mode in ("control", "indexed")
        }
    finally:
        benchmark.environment = original_env
        save()


if __name__ == "__main__":
    main()
