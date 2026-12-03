#!/usr/bin/env python3
"""Recompute the existing Python observer's intervals without rerunning a load."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import statistics

HEAD = "6edf1889b1ebb406d0e306c1003fb4637ece7e0a"
RUN = "https://github.com/inscripoem/magpie-lite/actions/runs/47072185189"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def audit(folder):
    verification = json.loads((folder / "verification.json").read_bytes())
    if not verification["verified"] or verification["head"] != HEAD or verification["run"] != RUN:
        raise ValueError("use the independently verified, fixed native run")
    paired = folder / "native-providers-30-catalog-pair"
    result = {"source_run": RUN, "source_head": HEAD, "verification_sha256": digest(folder / "verification.json"),
              "interpretation": "GIL contention is unproven: idle and load both show similar delays; these are sampled peaks, not continuous upper bounds.", "runs": []}
    for trial in sorted(paired.glob("[0-9][0-9]-*")):
        source = trial / "samples.json"
        rows = json.loads(source.read_bytes())
        all_gaps = [right["time_ms"] - left["time_ms"] for left, right in zip(rows, rows[1:])]
        phases = {}
        for phase in ("idle", "load"):
            gaps = [right["time_ms"] - left["time_ms"] for left, right in zip(rows, rows[1:]) if left["phase"] == right["phase"] == phase]
            if not gaps or min(gaps) <= 0:
                raise ValueError("the original phase has no positive intervals")
            phases[phase] = {"intervals": len(gaps), "median_gap_ms": statistics.median(gaps), "maximum_gap_ms": max(gaps)}
        result["runs"].append({"name": trial.name, "samples_sha256": digest(source), "phases": phases,
                               "all_intervals": len(all_gaps), "median_gap_ms": statistics.median(all_gaps),
                               "maximum_gap_ms": max(all_gaps),
                               "maximum_read_span_ms": max(row["read_span_ms"] for row in rows),
                               "maximum_discovery_span_ms": max(row["discovery_span_ms"] for row in rows)})
    if len(result["runs"]) != 6:
        raise ValueError("the fixed pair needs all six original trials")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as output:
        output.write(json.dumps(audit(args.run_directory.resolve()), indent=2) + "\n")
