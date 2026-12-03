#!/usr/bin/env python3
"""Verify the visible-window paired samples and their catalog acceptance traces."""
import argparse
import json
from pathlib import Path
import statistics as stats

HERE = Path(__file__).resolve().parent
CATALOG = "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def mib(size):
    return size / 2**20


def check_row(row, folder, accepted):
    result = read_json(folder / row["result"])
    checks = result["checks"]
    assert result["passed"] and result["mode"] == row["mode"]
    assert result["concurrency"] == len(checks["load_flows"]) == 30
    assert sorted(checks["load_accounts"].values()) == [15, 15]
    assert checks["before_switch_uploads"] == {"opened": 32, "complete": 32}
    assert checks["after_switch_uploads"] == {"opened": 33, "complete": 33}
    for key in ("visible_before_load", "visible_after_load", "visible_after_switch"):
        assert checks[key]["map_state"] == "IsViewable"
    peak = checks["memory"]["load"]["peak_sample"]
    roles = peak["processes"]
    bun, = [p for p in roles["gateway"] if p["name"].startswith("bun")]
    gateway, = [p for p in roles["gateway"] if p["pid"] != bun["pid"]]
    roster, = roles["roster"]
    assert peak["pss_bytes"] == row["peak_pss_bytes"] == sum(p["pss_bytes"] for p in (gateway, bun, roster))
    assert (bun["pid"] in accepted) == (row["mode"] != "control")
    if row["mode"] == "persisted":
        assert checks["persisted_selection"] == {"go_seed_backup": True, "slot": "fakeco#second"}
    return {
        "trial": row["trial"], "mode": row["mode"], "bun_pid": bun["pid"], "visible": True,
        "verified_requests": len(checks["load_flows"]),
        **({"persisted_selection": checks["persisted_selection"]} if row["mode"] == "persisted" else {}),
        "idle_median_pss_bytes": checks["memory"]["idle"]["median_pss_bytes"],
        "peak_pss_bytes": row["peak_pss_bytes"],
        "peak_rss_bytes": row["peak_rss_bytes"],
        "peak_read_span_ms": peak["read_span_ms"],
        "peak_display_read_span_ms": peak.get("display_read_span_ms"),
        "maximum_read_span_ms": row["maximum_read_span_ms"],
        "peak_roles_pss_bytes": {name: process["pss_bytes"] for name, process in
                                 (("rust", gateway), ("bun", bun), ("tk", roster))},
        "median_first_byte_ms": stats.median(f["first_byte_ms"] for f in checks["load_flows"]),
        "median_total_ms": stats.median(f["total_ms"] for f in checks["load_flows"]),
        "cpu_s": row["sampled_cpu_s"],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--adapter", type=Path, default=HERE / "adapter-half-close")
    p.add_argument("--trace-offset-file", type=Path, default=HERE / "visible-pairs.trace-offset")
    p.add_argument("--trace-file", type=Path, help="Exact saved acceptance JSONL for this trial set")
    p.add_argument("--compare-persistence", action="store_true", help="Both sides use indexed catalog reads")
    a = p.parse_args()
    modes = ("indexed", "persisted") if a.compare_persistence else ("control", "indexed")
    source = read_json(a.run / "summary.json")
    assert source["complete"] and source["concurrency"] == 30 and len(source["runs"]) == 6
    assert source["hashes"]["catalog"] == CATALOG
    adapter = read_json(a.adapter / "config.json")
    assert source["hashes"]["Bun_host"] == adapter["hostSha256"]
    if a.trace_file:
        raw_trace = a.trace_file.read_bytes()
    else:
        raw_trace = (a.adapter / "indexed.jsonl").read_bytes()[int(a.trace_offset_file.read_text()):]
    run_pids = {p["pid"] for row in source["runs"]
                for p in row["peak_sample"]["processes"]["gateway"] if p["name"].startswith("bun")}
    trace = [record for line in raw_trace.splitlines()
             if (record := json.loads(line))["pid"] in run_pids]
    indexed_trials = 6 if a.compare_persistence else 3
    assert len(trace) == indexed_trials
    assert all(t["indexed"] and t["sha256"] == CATALOG and t["entries"] == 326 for t in trace)
    accepted = {t["pid"] for t in trace}
    assert len(accepted) == indexed_trials
    rows = [check_row(row, a.run, accepted) for row in source["runs"]]
    assert accepted == {row["bun_pid"] for row in rows if row["mode"] != "control"}
    by_trial = {}
    for row in rows:
        pair = by_trial.setdefault(row["trial"], {})
        assert row["mode"] not in pair
        pair[row["mode"]] = row
    assert set(by_trial) == {1, 2, 3} and all(set(pair) == set(modes) for pair in by_trial.values())
    groups = {}
    for mode in modes:
        group = [row for row in rows if row["mode"] == mode]
        groups[mode] = {
            "trials": len(group),
            "peak_median_pss_mib": mib(stats.median(row["peak_pss_bytes"] for row in group)),
            "peak_min_pss_mib": mib(min(row["peak_pss_bytes"] for row in group)),
            "peak_max_pss_mib": mib(max(row["peak_pss_bytes"] for row in group)),
            "idle_median_pss_mib": mib(stats.median(row["idle_median_pss_bytes"] for row in group)),
            "per_trial_median_first_byte_ms": [row["median_first_byte_ms"] for row in group],
            "peak_read_span_ms": [row["peak_read_span_ms"] for row in group],
            "peak_display_read_span_ms": [row["peak_display_read_span_ms"] for row in group],
            "maximum_load_read_span_ms": [row["maximum_read_span_ms"] for row in group],
            "median_role_pss_mib_at_selected_total_peaks": {
                role: mib(stats.median(row["peak_roles_pss_bytes"][role] for row in group))
                for role in ("rust", "bun", "tk")
            },
        }
    previous, candidate = modes
    diffs = [mib(pair[previous]["peak_pss_bytes"] - pair[candidate]["peak_pss_bytes"])
             for pair in by_trial.values()]
    result = {
        "status": "passed", "scope": "visible C/Tk Providers window plus Rust and Bun on Linux",
        "measurement": "PSS sum excludes fixture Xvfb; process reads are sequential",
        "workload": "3 alternating pairs, 30 verified simultaneous fixture streams per trial",
        "hashes": {**source["hashes"], "patched_Bun_host": adapter["patchedSha256"],
                   "catalog_manifest": adapter["manifestSha256"]},
        "verified_loaded_streams": sum(row["verified_requests"] for row in rows),
        "modes": groups, "paired_peak_reductions_mib": diffs, "median_paired_reduction_mib": stats.median(diffs),
        "runs": rows, "acceptance_trace": trace,
    }
    a.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"modes": groups, "paired_peak_reductions_mib": diffs}, indent=2))


if __name__ == "__main__":
    main()
