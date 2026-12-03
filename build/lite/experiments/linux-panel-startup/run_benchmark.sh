#!/usr/bin/env bash
set -euo pipefail

control=$(realpath "$1")
candidate=$(realpath "$2")
bun=$(realpath "$3")
checks=$(realpath -m "$4")
mode=${5:-}
lite=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
mkdir -p "$checks"
export LC_ALL=C.UTF-8

if [ "$mode" != --tray-first ]; then
  /usr/bin/python3 "$lite/benchmark.py" "$control" "$candidate" --bun "$bun" \
    --mixed-plugins --trials 3 --concurrency 5 30 --settle-seconds 10 \
    --note 'Lite control versus Linux panel deferral overlay, both serving headlessly' \
    --out "$checks/headless.json"
fi

dbus-run-session -- xvfb-run -a -s '-screen 0 1280x1024x24' bash -euo pipefail -s -- \
  "$lite" "$control" "$candidate" "$bun" "$checks" "$mode" <<'BASH'
lite=$1 control=$2 candidate=$3 bun=$4 checks=$5 mode=$6
openbox --sm-disable > "$checks/wm.log" 2>&1 &
wm=$!
/usr/bin/python3 "$lite/native_fixture.py" > "$checks/watcher.jsonl" 2>&1 &
watcher=$!
trap 'kill "$wm" "$watcher" 2>/dev/null || true; wait "$wm" "$watcher" 2>/dev/null || true' EXIT
gdbus wait --session --timeout 10 org.kde.StatusNotifierWatcher
flags=(--native-main)
profile=native-main
note='Lite control versus Linux panel deferral overlay, main visible without a panel request'
if [ "$mode" = --tray-first ]; then
  flags=(--native-tray --deferred-tray-panel)
  profile=native-tray
  note='Lite control versus Linux panel deferral overlay, neither window requested from a fresh tray launch'
fi
/usr/bin/python3 "$lite/benchmark.py" "$control" "$candidate" --bun "$bun" \
  "${flags[@]}" --mixed-plugins --trials 3 --concurrency 5 30 --settle-seconds 10 \
  --note "$note" --out "$checks/$profile.json"
BASH

/usr/bin/python3 - "$checks" "$mode" <<'PY'
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys

directory = Path(sys.argv[1])
profiles = (("headless", {"upstream": 0, "lite": 0}), ("native-main", {"upstream": 2, "lite": 1}))
if sys.argv[2] == "--tray-first":
    profiles = (("native-tray", {"upstream": 1, "lite": 0}),)
summary = {}
for profile, renderers in profiles:
    rows = json.loads((directory / f"{profile}.json").read_text())["runs"]
    expected = {(variant, n, trial) for variant in renderers for n in (5, 30) for trial in (1, 2, 3)}
    keys = {(row["variant"], row["concurrency"], row["trial"]) for row in rows}
    if len(rows) != len(expected) or keys != expected:
        raise SystemExit(f"incomplete paired comparison for {profile}")
    for row in rows:
        if (not row["all_streams_verified"] or not row["synthetic_account_requests"]
                or len(row["requests"]) != row["concurrency"]):
            raise SystemExit(f"{profile} did not verify both plugins and its complete streams")
        expected_renderers = renderers[row["variant"]]
        if profile == "native-main" and not (row["main_window_xid"] and row["pre_load_settle_seconds"] > 3):
            raise SystemExit("native main was not visible or did not settle beyond panel prewarm")
        post_load, = row["post_load_idle"]
        if post_load["elapsed_seconds"] != 10:
            raise SystemExit(f"incomplete post-load sample for {profile}")
        for stage, metrics in (("idle", row["idle"]), ("load", row["load"]), ("post-load", post_load)):
            counts = metrics["webkit_web_process_counts"]
            if len(counts) != metrics["samples"] or set(counts) != {expected_renderers}:
                identity = f"{profile}/{row['variant']}/{row['concurrency']}/{row['trial']}/{stage}"
                raise SystemExit(f"{identity} expected {expected_renderers} WebKit renderer(s) per sample, got {counts}")
    summary[profile] = {}
    for n in (5, 30):
        summary[profile][n] = {}
        for variant, label in (("upstream", "control"), ("lite", "candidate")):
            cohort = [row for row in rows if row["variant"] == variant and row["concurrency"] == n]
            total = sorted(req["total_ms"] for row in cohort for req in row["requests"])
            first_byte = sorted(req["first_byte_ms"] for row in cohort for req in row["requests"])
            p95 = ceil(.95 * len(total)) - 1
            summary[profile][n][label] = {
                "idle_pss_mib": round(median(row["idle"]["median_pss_bytes"] for row in cohort) / 2**20, 2),
                "peak_load_pss_mib": round(median(row["load"]["peak_pss_bytes"] for row in cohort) / 2**20, 2),
                "post_load_pss_mib": round(median(row["post_load_idle"][0]["median_pss_bytes"] for row in cohort) / 2**20, 2),
                "load_cpu_s": round(median(row["load"]["sampled_cpu_s"] for row in cohort), 2),
                "request_total_p95_ms": round(total[p95], 2),
                "request_first_byte_p95_ms": round(first_byte[p95], 2),
            }
report = json.dumps(summary, indent=2)
(directory / "summary.json").write_text(report + "\n")
print(report)
PY
