#!/usr/bin/env python3
"""Reject a carrier trial that only exercised the ordinary host body route."""

import argparse
import json
from pathlib import Path


def check(report, mode, control_events, carrier_events):
    if mode not in ("iterator", "socket") or set(report) != {"control", mode}:
        raise ValueError("require the ordinary control and exactly one requested carrier")
    result = {}
    for name, events, expected in (("control", control_events, (0, 0)),
                                   (mode, carrier_events, (4, 2))):
        opens = complete = 0
        for event in events:
            if event == "opened":
                opens += 1
            elif event == "complete":
                complete += 1
                if complete > opens:
                    raise ValueError(f"{name}: completion preceded an opening")
            else:
                raise ValueError(f"{name}: unknown carrier trace event {event!r}")
        if (opens, complete) != expected:
            raise ValueError(f"{name}: require opened/complete {expected}, got {(opens, complete)}")
        row = report[name]
        if (row.get("upload_opens"), row.get("complete_uploads")) != expected:
            raise ValueError(f"{name}: JSON counts do not match the required raw trace")
        if row.get("cancel", {}).get("upstream_stopped") is not True:
            raise ValueError(f"{name}: the canceled vendor did not stop")
        for case in ("complete", "truncated", "recovered"):
            if not isinstance(row.get(case), dict) or not row[case]:
                raise ValueError(f"{name}: missing {case} result")
        for case in ("complete", "recovered"):
            if (row[case].get("done") is not True or row[case].get("errors") != []
                    or row[case].get("disconnect") is not None
                    or not isinstance(row[case].get("events"), int) or row[case]["events"] <= 0):
                raise ValueError(f"{name}: incomplete {case} stream")
        result[name] = {"opened": opens, "complete": complete}
    for case in ("complete", "truncated", "recovered"):
        if report["control"][case] != report[mode][case]:
            raise ValueError(f"{case}: differs from the ordinary host route")
    return {"passed": True, "mode": mode, "raw_trace_counts": result,
            "interpretation": "Carrier activation and the existing four-case gateway fixture only; not complete compatibility."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("iterator", "socket"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text())
        root = args.report.resolve().parent
        control = root / "control.route.log"
        control_events = control.read_text().splitlines() if control.exists() else []
        carrier_events = (root / f"{args.mode}.route.log").read_text().splitlines()
        result = check(report, args.mode, control_events, carrier_events)
    except (ValueError, OSError, TypeError, KeyError) as error:
        result = {"passed": False, "error": str(error)}
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
