#!/usr/bin/env python3
"""Independently recheck allocator pair streams, pins, identities and summaries."""
import argparse
import hashlib
import json
from math import ceil, isclose
from pathlib import Path
from statistics import median

from prepare import digest, require


def read(path):
    return json.loads(path.read_bytes())


def metrics(rows):
    peaks = [row["memory"]["load"]["peak_pss_bytes"] / 2**20 for row in rows]
    flows = [flow for row in rows for flow in row["flows"]]
    def p95(field):
        return sorted(flow[field] for flow in flows)[ceil(len(flows) * .95) - 1]
    return {"streams": len(flows), "peaks_mib": peaks, "median_peak_mib": median(peaks),
            "max_peak_mib": max(peaks), "cpu_median_s": median(row["memory"]["load"]["sampled_cpu_s"] for row in rows),
            "p95_first_byte_ms": p95("first_byte_ms"), "p95_total_ms": p95("total_ms")}


def verify(run, adapters, reference):
    summary = read(run / "summary.json")
    prepared = read(adapters / "prepared.json")
    require(summary["complete"] and summary["concurrency"] == 30 and len(summary["runs"]) == 6, "the complete three pairs are required")
    require(summary["content_bytes_per_stream"] == 4 << 20 and summary["content_events_per_stream"] == 1024,
            "the standard body or event count changed")
    require(summary["read_chunk_bytes"] == 16 << 10 and summary["read_pause_seconds"] == .005, "the slow-reader load changed")
    require(summary["prepared_sha256"] == digest(adapters / "prepared.json") and summary["pins"] == prepared["pins"], "preparation differs")
    pins = summary["pins"]
    require(digest(reference) == pins["sources"][pins["reference"]], "the frozen Go reference changed")
    go = read(reference)
    expected_pins = {account: row["pin"] for account, row in go["raw"]["before_accounts"].items()}
    expected_models = {row["id"].split("/", 1)[1] for row in go["raw"]["cold_models"]["data"]}
    expected_sha = hashlib.sha256(("0123456789abcdef" * 256 * 1024).encode()).hexdigest()
    order = [(1, "control"), (1, "purge-zero"), (2, "purge-zero"), (2, "control"), (3, "control"), (3, "purge-zero")]
    require([(entry["trial"], entry["mode"]) for entry in summary["runs"]] == order, "the interleaved order changed")
    groups = {"control": [], "purge-zero": []}
    identities, wire_hashes, checked = set(), set(), []
    for entry in summary["runs"]:
        mode = entry["mode"]
        row = read(run / entry["file"])
        samples = read((run / entry["file"]).with_name("samples.json"))
        delay = 100 if mode == "control" else 0
        require(row["passed"] and row["mode"] == "rust" and row["transport"] == "socket", "a case failed")
        require(row["allocator_mode"] == mode and row["purge_delay"] == delay, "the allocator mode changed")
        require(row["pins"] == expected_pins and row["vendor_counts"] == {"few": 15, "many-4567": 15}, "Go pin or vendor credential differs")
        require(len(row["flows"]) == len(row["vendor_calls"]) == 30, "the actual concurrency ledger differs")
        require(row["uploads"]["opened"] == row["uploads"]["complete"] == 30, "a half-close upload did not complete")
        for pin in expected_pins.values():
            require(sum(flow["pin"] == pin for flow in row["flows"]) == 15, "a pin did not serve exactly fifteen calls")
        for call in row["vendor_calls"]:
            scope = {"fake-1"} if call["account"] == "few" else expected_models
            require(call["model"] == call["plugin_model"] == "fake-1" and set(call["plugin_models"]) == scope,
                    "the plugin received a different vendor model or account scope")
        for flow in row["flows"]:
            require(flow["text_sha256"] == expected_sha and flow["content_events"] == 1024 and
                    flow["finish_events"] == flow["terminal_events"] == 1, "a complete SSE response differs")
            wire_hashes.add(flow["wire_sha256"])
        roots, buns = set(), set()
        for sample in samples:
            require(len(sample["processes"]) == 2, "a sampled descendant is missing or unexpected")
            bun = [p for p in sample["processes"] if p["name"] == "bun"]
            require(len(bun) == 1 and bun[0]["pid"] == entry["bun_pid"], "a sampled Bun PID changed")
            buns.add((bun[0]["pid"], bun[0]["born"]))
            roots.update((p["pid"], p["born"]) for p in sample["processes"] if p["name"] != "bun")
        require(len(roots) == len(buns) == 1 and not identities.intersection(roots | buns), "the process identities changed or were reused")
        identities.update(roots | buns)
        for stage in ("idle", "load"):
            rows = [sample for sample in samples if sample["stage"] == stage]
            require(rows and len(rows) == row["memory"][stage]["samples"], "a sampled phase is missing")
            for metric in ("pss_bytes", "rss_bytes"):
                totals = [sum(p[metric] for p in sample["processes"]) for sample in rows]
                require(max(totals) == row["memory"][stage]["peak_" + metric] and
                        median(totals) == row["memory"][stage]["median_" + metric], "phase memory totals differ")
            cpu = {}
            for sample in rows:
                for p in sample["processes"]:
                    cpu.setdefault((p["pid"], p["born"]), []).append(p["cpu_s"])
            require(all(values == sorted(values) for values in cpu.values()), "a live process CPU counter regressed")
            elapsed = sum(max(values) - values[0] for values in cpu.values())
            require(isclose(elapsed, row["memory"][stage]["sampled_cpu_s"], abs_tol=1e-9), "phase CPU recomputation differs")
        injection, = row["allocator_injection"]
        require(injection["pid"] == row["bun_pid"] == entry["bun_pid"] and injection["purge_delay"] == delay and
                injection["config_sha256"] == prepared["modes"][mode]["config.json"] and
                injection["bun_sha256"] == pins["bun_sha256"] and not injection["verbose"] and not injection["explicit_gc"],
                "the injection does not bind the sampled Bun")
        require(injection in [json.loads(line) for line in (adapters / mode / "starts.jsonl").read_text().splitlines()], "the original injection log lacks this PID")
        acceptance, = row["index_acceptance"]
        require(acceptance == {"pid": entry["bun_pid"], "indexed": True, "sha256": pins["catalog_sha256"], "entries": 326},
                "the actual indexed Bun differs")
        require(acceptance in [json.loads(line) for line in (adapters / "catalog/indexed/indexed.jsonl").read_text().splitlines()],
                "the original index log lacks this PID")
        groups[mode].append(row)
        checked.append({"trial": entry["trial"], "mode": mode, "bun_pid": entry["bun_pid"],
                        "peak_pss_bytes": row["memory"]["load"]["peak_pss_bytes"],
                        "allocator_injection": injection, "index_acceptance": acceptance})
    recalculated = {mode: metrics(rows) for mode, rows in groups.items()}
    require(recalculated == summary["metrics"] and len(wire_hashes) == 1, "summary or complete wire digests differ")
    return {"passed": True, "scope": summary["scope"], "metric": "sum of Linux PSS; no GUI or native macOS",
            "verified_streams": 180, "original_go_pins": expected_pins, "wire_sha256": next(iter(wire_hashes)),
            "pins": pins, "metrics": recalculated, "runs": checked}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--adapters", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.run, args.adapters, args.reference)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["metrics"], indent=2))


if __name__ == "__main__":
    main()
