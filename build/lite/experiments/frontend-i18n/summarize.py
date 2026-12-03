#!/usr/bin/env python3
"""Verify stored component samples and summarize the three language pairs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import statistics


def median(values):
    return statistics.median(values)


def summarize(report):
    assert report["complete"] is True
    rows = report["runs"]
    assert [(r["trial"], r["mode"]) for r in rows] == [(1, "raw"), (1, "getter"), (2, "getter"), (2, "raw"), (3, "raw"), (3, "getter")]
    totals = []
    for row in rows:
        assert not row["pageErrors"]
        assert len(row["natural"]) == 3
        assert all(d["getter"] == "undefined" and d["writable"] for d in row["descriptors"].values())
        membership = None
        for sample in row["natural"]:
            processes = sample["processes"]
            assert len({p["pid"] for p in processes}) == len(processes)
            roots = [p for p in processes if p["role"] == "browser"]
            assert len(roots) == 1 and roots[0]["pid"] == row["root"] and roots[0]["birth"] == row["rootBirth"]
            assert all(p["image"] in ("/usr/lib/chromium/chromium", "/usr/lib/chromium/chrome_crashpad_handler") for p in processes)
            assert sample["pssBytes"] == sum(p["pssBytes"] for p in processes)
            assert sample["rssBytes"] == sum(p["rssBytes"] for p in processes)
            identity = {(p["pid"], p["birth"], p["imageDevice"], p["imageInode"]) for p in processes}
            if membership is None:
                membership = identity
            assert membership == identity
            assert sample["javascript"]["usedSize"] > 0
        totals.append({
            "trial": row["trial"], "mode": row["mode"],
            "natural_browser_group_median_pss_bytes": median(s["pssBytes"] for s in row["natural"]),
            "natural_browser_group_maximum_pss_bytes": max(s["pssBytes"] for s in row["natural"]),
            "natural_js_used_bytes": median(s["javascript"]["usedSize"] for s in row["natural"]),
            "forced_gc_retained_js_used_bytes": row["retainedHeapAfterForcedGC"]["usedSize"],
            "fixture_page_ready_ms": row["readyMS"],
            "owned_processes": len(membership),
        })
    for trial in range(1, 4):
        a, b = (next(r for r in rows if r["trial"] == trial and r["mode"] == mode) for mode in ("raw", "getter"))
        assert a["switches"] == b["switches"]
    grouped = {}
    for mode in ("raw", "getter"):
        matching = [r for r in totals if r["mode"] == mode]
        grouped[mode] = {
            "median_natural_browser_pss_bytes": median(r["natural_browser_group_median_pss_bytes"] for r in matching),
            "maximum_natural_browser_pss_bytes": max(r["natural_browser_group_maximum_pss_bytes"] for r in matching),
            "median_natural_js_used_bytes": median(r["natural_js_used_bytes"] for r in matching),
            "median_forced_gc_retained_js_used_bytes": median(r["forced_gc_retained_js_used_bytes"] for r in matching),
            "median_fixture_page_ready_ms": median(r["fixture_page_ready_ms"] for r in matching),
        }
    return {
        "verified": True, "scope": report["scope"], "pairs": 3, "natural_samples": 18,
        "trials": totals, "grouped": grouped,
        "getter_minus_raw_natural_pss_bytes": grouped["getter"]["median_natural_browser_pss_bytes"] - grouped["raw"]["median_natural_browser_pss_bytes"],
        "verdict": "Reject this candidate: the actual builtin registrations eagerly materialize every language, natural browser PSS rises, and initial property descriptors differ.",
        "forced_gc": "Diagnostic only, after the natural PSS samples. No forced GC is used to claim an application memory result.",
        "limits": ["Linux headless Chromium component, not a native WebView or Magpie process-tree budget", "No requests, gateway or plugin Bun host measured", "Three pairs describe this fixture and do not establish statistical significance for page readiness", "Initial language-property descriptors differ from the upstream data properties"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    body = args.report.read_bytes()
    result = summarize(json.loads(body))
    result["raw_result_sha256"] = sha256(body).hexdigest()
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
