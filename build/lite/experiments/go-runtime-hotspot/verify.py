#!/usr/bin/env python3
"""Verify every archived sample and summarize all eight predeclared pairs."""
import argparse
import gzip
from hashlib import file_digest
import json
from math import ceil, isclose, isfinite
from pathlib import Path
import statistics


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def p95(rows, key):
    values = sorted(row[key] for row in rows)
    return values[ceil(.95 * len(values)) - 1]


def spread(values):
    return {"median": statistics.median(values), "min": min(values), "max": max(values)}


def check_run(folder, row):
    saved = read(folder / "result.json")
    require(saved == {key: value for key, value in row.items() if key not in ("trial", "mode")}, "per-run result differs")
    samples = read(folder / "samples.json")
    proof = row["load"]["bare_output_fixture"]
    require(proof["mode"] == row["mode"], "mode proof differs")
    images = row["load"]["process_images"]
    require(sum(image["role"] == "gateway" for image in images) == 1, "missing gateway image")
    require(sum(image["role"] == "bun" for image in images) == 1, "missing Bun image")
    require(next(image["pid"] for image in images if image["role"] == "gateway") == proof["pid"], "mode PID differs")
    pids = {image["pid"] for image in images}
    for stage in ("idle", "load"):
        selected = [sample for sample in samples if sample["stage"] == stage and sample["processes"]]
        metrics = row[stage]
        require(metrics["samples"] == len(selected), "sample count differs")
        require(metrics["bare_output_fixture"] == proof, "stage mode proof differs")
        require(all({proc["pid"] for proc in sample["processes"]} == pids for sample in selected), "incomplete process tree sample")
        for name in ("pss_bytes", "rss_bytes"):
            totals = [sum(proc[name] for proc in sample["processes"]) for sample in selected]
            require(metrics["peak_" + name] == max(totals), "tree peak differs")
            require(metrics["median_" + name] == statistics.median(totals), "tree median differs")
        intervals = {}
        for sample in selected:
            for proc in sample["processes"]:
                identity = proc["pid"], proc["born"]
                first, last = intervals.get(identity, (proc["cpu_s"], proc["cpu_s"]))
                intervals[identity] = first, max(last, proc["cpu_s"])
        cpu = sum(last - first for first, last in intervals.values())
        require(isclose(cpu, metrics["sampled_cpu_s"], abs_tol=1e-8), "sampled CPU differs")
    require(row["concurrency"] == 30 and len(row["requests"]) == 30 and row["all_streams_verified"], "request coverage differs")
    for request in row["requests"]:
        require(all(isfinite(request[key]) for key in ("first_byte_ms", "total_ms")), "invalid latency")
        require(0 <= request["first_byte_ms"] <= request["total_ms"], "latency order differs")
    accounts = row["synthetic_account_requests"]
    require(accounts.get("synthetic-alternate-key", 0) == 15 and sum(accounts.values()) == 30, "both plugin credentials were not used")
    heap = folder / "post-load.heap.pb.gz"
    require(len(gzip.decompress(heap.read_bytes())) > 0, "invalid compressed heap")
    require(row["post_load_go_heap"]["pid"] == proof["pid"], "heap belongs to another Go process")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    build = read(evidence / "build-source-lock.json")
    manifest = read(evidence / "archive-manifest.json")
    for name, want in manifest["compiled_source_snapshots"].items():
        require(digest(evidence / name) == want, "compiled source snapshot changed")
    generated = read(evidence / "generated-source-lock.json")["generated_sources"]
    functional = read(evidence / "functional/source-lock.json")["generated_sources"]
    require(generated == functional, "functional and measured Go source bytes differ")
    require(build["functional_generated_sources_identical"], "functional binding missing")
    require(build["assets"]["sha256"] == "741af8f9ceaa6070b6304279ab19b40369d2ef52fdac6e82a07fc3316aa9a5d9", "frontend input differs")
    require(build["binary"]["verified_assets_offset"] >= 0, "actual asset embedding was not verified")
    all_runs, pairs, groups = [], [], {}
    previous = None
    for label, count in (("first-three", 3), ("repeat-five", 5)):
        folder = evidence / label
        report = read(folder / "paired.json")
        require(report["binary"]["sha256"] == build["binary"]["sha256"], "different CLI binary")
        if previous:
            require(all(report[key] == previous[key] for key in ("binary", "bun", "sources", "workload")), "repeated input parameters changed")
        previous = report
        expected = [(trial, mode) for trial in range(1, count + 1)
                    for mode in (("control", "reuse") if trial % 2 else ("reuse", "control"))]
        require([(row["trial"], row["mode"]) for row in report["runs"]] == expected, "fixed run order or coverage differs")
        for row in report["runs"]:
            check_run(folder / f"trial-{row['trial']}-{row['mode']}", row)
        for trial in range(1, count + 1):
            choices = {row["mode"]: row for row in report["runs"] if row["trial"] == trial}
            c, r = choices["control"], choices["reuse"]
            pair = {"pair": len(pairs) + 1, "group": label, "trial": trial}
            for mode, row in choices.items():
                pair[mode] = {"peak_pss_bytes": row["load"]["peak_pss_bytes"],
                              "sampled_cpu_s": row["load"]["sampled_cpu_s"],
                              "first_byte_p95_ms": p95(row["requests"], "first_byte_ms"),
                              "total_p95_ms": p95(row["requests"], "total_ms"),
                              "post_load_live_heap_bytes": row["post_load_go_heap"]["liveHeap"],
                              "post_load_gc_count": row["post_load_go_heap"]["numGC"]}
            pair["reuse_minus_control"] = {key: pair["reuse"][key] - pair["control"][key] for key in pair["control"]}
            pairs.append(pair)
        groups[label] = report["runs"]
        all_runs += report["runs"]
    preflight = read(evidence / "repeat-five-preflight.json")
    require(preflight["fixed_extra_pairs"] == 5 and preflight["binary_sha256"] == build["binary"]["sha256"], "repeat predeclaration differs")
    modes = {}
    for mode in ("control", "reuse"):
        rows = [row for row in all_runs if row["mode"] == mode]
        requests = [request for row in rows for request in row["requests"]]
        modes[mode] = {"peak_pss_bytes": spread([row["load"]["peak_pss_bytes"] for row in rows]),
                       "sampled_cpu_s": spread([row["load"]["sampled_cpu_s"] for row in rows]),
                       "requests": len(requests), "first_byte_p95_ms": p95(requests, "first_byte_ms"),
                       "total_p95_ms": p95(requests, "total_ms")}
    deltas = {key: spread([pair["reuse_minus_control"][key] for pair in pairs]) for key in pairs[0]["control"]}
    regressed = sum(pair["reuse_minus_control"]["peak_pss_bytes"] > 0 for pair in pairs)
    checks = {}
    for name, expected_passes in (("ordinary", 30), ("contracts", 1453), ("race", 1483)):
        folder = evidence / "functional" / name
        result = read(folder / "result.json")
        events = [json.loads(line) for line in (folder / "tests.jsonl").read_text().splitlines() if line.startswith("{")]
        passes = sum(row["Action"] == "pass" and bool(row.get("Test")) for row in events)
        require(result["exit_code"] == 0 and passes == result["passed_tests"] == expected_passes, "functional result differs")
        require(not any(row["Action"] in ("fail", "skip") for row in events), "functional failure or skip")
        checks[name] = {"passes": passes, "failures": 0, "skips": 0}
    result = {"decision": "retain as a negative experiment; do not adopt in production",
              "pairs": pairs, "mode_summary": modes, "paired_deltas": deltas,
              "peak_pss_regressed_pairs": regressed, "peak_pss_improved_pairs": len(pairs) - regressed,
              "load_streams_verified": len(all_runs) * 30, "warmup_streams_checked_by_original_harness": len(all_runs) * 2,
              "heap_profiles_verified": len(all_runs), "functional_checks": checks,
              "scope": "Linux headless stock Go/Bun framed path; allocation reduction alone did not give stable process-tree or latency savings"}
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key not in ("pairs", "paired_deltas")}, indent=2))


if __name__ == "__main__":
    main()
