#!/usr/bin/env python3
"""Verify and summarize the paired persisted native-roster runs."""
import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median

MODES = ("persisted", "views")


def mib(value):
    return value / 2**20


def bun_of(sample):
    bun, = (proc for proc in sample["processes"]["gateway"] if proc["name"] == "bun")
    return bun


def process_run(folder, summary_row, current, concurrency):
    path = folder / summary_row["result"]
    row = json.loads(path.read_text())
    checks = row["checks"]
    bench = checks["memory"]
    flows = checks["load_flows"]
    if not row["passed"] or len(flows) != concurrency or not checks["persisted_selection"]["go_seed_backup"]:
        raise ValueError("unverified persisted workload")
    if checks["visible_before_load"]["map_state"] != "IsViewable" or checks["visible_after_load"]["map_state"] != "IsViewable":
        raise ValueError("native roster was not visible during the trial")
    if checks["after_switch_uploads"] != {"opened": concurrency + 3, "complete": concurrency + 3}:
        raise ValueError("socket carrier did not complete all checked uploads")
    loaded = bench["load"]
    if loaded != {key: summary_row[key] for key in loaded}:
        raise ValueError("load summary disagrees with the run output")
    samples = json.loads(path.with_name("samples.json").read_text())
    peak = loaded["peak_sample"]
    bun = bun_of(peak)
    catalog = current.get(bun["pid"])
    if not catalog or not catalog["indexed"]:
        raise ValueError("measured Bun child did not use the indexed model catalog")
    roles = {
        "bun": bun["pss_bytes"],
        "rust": next(proc["pss_bytes"] for proc in peak["processes"]["gateway"] if proc["pid"] != bun["pid"]),
        "tk": peak["processes"]["roster"][0]["pss_bytes"],
    }
    item = {
        "trial": summary_row["trial"], "mode": summary_row["mode"],
        "streams": len(flows), "pss_mib": mib(loaded["peak_pss_bytes"]),
        "cpu_s": loaded["sampled_cpu_s"], "read_span_ms": peak["read_span_ms"],
        "role_pss_mib_at_tree_peak": {name: mib(value) for name, value in roles.items()},
        "idle_bun_pss_mib": mib(median(
            bun_of(sample)["pss_bytes"] for sample in samples if sample["phase"] == "idle")),
        "load_bun_pss_mib": [mib(bun_of(sample)["pss_bytes"]) for sample in samples if sample["phase"] == "load"],
    }
    return item, flows


def summarize(folder, adapters):
    raw = json.loads((folder / "summary.json").read_text())
    if not raw["complete"]:
        raise ValueError("paired workload did not finish")
    grouped = {mode: [] for mode in MODES}
    catalog = {}
    for mode in MODES:
        name = "control" if mode == "persisted" else mode
        trace = (adapters / name / "indexed.jsonl").read_text().splitlines()
        for line in trace:
            entry = json.loads(line)
            if entry["sha256"] != raw["hashes"]["catalog"] or entry["entries"] != 326:
                raise ValueError("measured catalog digest or entry count changed")
            catalog[entry["pid"]] = entry
    for row in raw["runs"]:
        grouped[row["mode"]].append(process_run(folder, row, catalog, raw["concurrency"]))

    def aggregate(rows):
        pss = [item["pss_mib"] for item, _flows in rows]
        flows = [flow for _item, flows in rows for flow in flows]
        def p95(key):
            return sorted(row[key] for row in flows)[ceil(.95 * len(flows)) - 1]
        return {
            "streams": len(flows), "pss_mib_by_trial": pss,
            "peak_median_pss_mib": median(pss), "peak_max_pss_mib": max(pss),
            "sampled_cpu_median_s": median(item["cpu_s"] for item, _flows in rows),
            "role_median_pss_mib_at_tree_peak": {role: median(
                item["role_pss_mib_at_tree_peak"][role] for item, _flows in rows)
                for role in ("rust", "bun", "tk")},
            "p95_first_byte_ms": p95("first_byte_ms"), "p95_total_ms": p95("total_ms"),
        }

    modes = {mode: aggregate(rows) for mode, rows in grouped.items()}
    return {"workload": "Rust + Bun + visible native Providers roster, persisted account",
            "hashes": raw["hashes"], "concurrency": raw["concurrency"], "modes": modes,
            "paired_delta_pss_mib": [b - a for a, b in zip(
                *(modes[mode]["pss_mib_by_trial"] for mode in MODES), strict=True)],
            "runs": [item for item, _f in sorted((t for rows in grouped.values() for t in rows),
                      key=lambda t: (t[0]["trial"], t[0]["mode"]))]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("combined", type=Path)
    parser.add_argument("adapters", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.combined, args.adapters), indent=2))


if __name__ == "__main__":
    main()
