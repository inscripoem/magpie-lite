#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 4 || $# -gt 5 || ( $# -eq 5 && $5 != --tray-first ) ]]; then
  printf 'Usage: %s CONTROL CANDIDATE BUN OUT [--tray-first]\n' "$0" >&2
  exit 2
fi
control=$1
candidate=$2
bun=$3
checks=$4
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$checks"

native() {
  local binary=$1 name=$2 order=$3 count=$4
  shift 4
  local status=0 file
  LITE_NATIVE_SESSION_CHILD=1 LC_ALL=C.UTF-8 timeout -k 5s 90s \
    dbus-run-session -- xvfb-run -a -s '-screen 0 1280x1024x24' \
    /usr/bin/python3 "$here/check_panel.py" "$binary" --bun "$bun" \
      --out "$checks/$name" --case "$order" --renderers-before-panel "$count" "$@" \
      > "$checks/$name.log" 2>&1 || status=$?

  printf '%s exited %s\n' "$name" "$status"
  tail -n 100 "$checks/$name.log"
  if [ "$status" -eq 0 ]; then
    /usr/bin/python3 - "$checks/$name/result.json" <<'PY' || status=$?
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if report["passed"] is not True:
    raise SystemExit("candidate did not publish a passing report")
print(json.dumps({key: report[key] for key in ("panel_case", "observed_renderer_counts", "times")}))
PY
  else
    for file in result.json app.log wm.log watcher.jsonl; do
      if [ -f "$checks/$name/$file" ]; then
        tail -n 100 "$checks/$name/$file"
      fi
    done
  fi
  return "$status"
}

paired() {
  local scenario=$1 prefix=$2 control_count=$3 candidate_count=$4
  shift 4
  local trial variant failed=0
  local -a variants
  for trial in 1 2 3; do
    variants=(control candidate)
    if [ "$trial" = 2 ]; then
      variants=(candidate control)
    fi
    for variant in "${variants[@]}"; do
      if [ "$variant" = control ]; then
        native "$control" "$prefix-$variant-$trial" "$scenario" "$control_count" "$@" || failed=1
      else
        native "$candidate" "$prefix-$variant-$trial" "$scenario" "$candidate_count" --expect-history-marker || failed=1
      fi
    done
  done
  return "$failed"
}

timing() {
  /usr/bin/python3 - "$checks" "$1" "$2" <<'PY'
import json
from pathlib import Path
from statistics import median
import sys

directory, prefix, scope = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
values = {"control": [], "candidate": []}
for trial in (1, 2, 3):
    for variant, measurements in values.items():
        report = json.loads((directory / f"{prefix}-{variant}-{trial}" / "result.json").read_text())
        if not report["passed"]:
            raise SystemExit(f"{prefix} timing has a failed trial for {variant}")
        measurements.append(report["times"]["first_panel_ax_content_ms"])
summary = {
    "scope": scope,
    "first_panel_ax_content_ms": {
        variant: {"values": measurements, "median": median(measurements)}
        for variant, measurements in values.items()
    },
}
report = json.dumps(summary, indent=2)
(directory / f"{prefix}-timing.json").write_text(report + "\n")
print(report)
PY
}

if [ "${5:-}" = --tray-first ]; then
  failures=0
  paired default-tray tray-first 1 0 --expect-history-marker || failures=1
  for case in direct-panel main-first history-panel history-window-tray history-lightweight \
              tray-history-panel tray-history-window tray-history-lightweight; do
    control_count=1
    candidate_count=1
    case "$case" in
      history-panel) control_count=2; candidate_count=2 ;;
      tray-history-window|tray-history-lightweight) candidate_count=0 ;;
    esac
    native "$control" "$case-control" "$case" "$control_count" --expect-history-marker || failures=1
    native "$candidate" "$case-candidate" "$case" "$candidate_count" --expect-history-marker || failures=1
  done
  timing tray-first 'tray activation to AX panel content, settled tray and gateway, fresh profiles' || failures=1
  exit "$failures"
fi

status=0
native "$control" old-red main-first 1 || status=$?
failures=0
/usr/bin/python3 - "$status" "$checks/old-red/result.json" <<'PY' || failures=1
import json
from pathlib import Path
import sys

status = int(sys.argv[1])
report = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
checks = [entry["name"] for entry in report["checks"]]
if (status != 1 or report["passed"] is not False or checks != ["before-first-panel"]
        or "cleanup_error" in report or "diagnostic_error" in report
        or not report.get("error", "").startswith("RendererCountMismatch:")
        or not report["error"].endswith(", current=2")
        or max(report["observed_renderer_counts"], default=0) != 2):
    raise SystemExit("control did not fail specifically for its second, unrequested renderer")
print("Confirmed the old-red fresh main launch after the real provider form was ready")
PY

paired main-first main-first 2 1 || failures=1

for case in default-tray direct-panel history-panel history-window-tray history-lightweight; do
  renderers=1
  if [ "$case" = history-panel ]; then
    renderers=2
  fi
  native "$candidate" "$case" "$case" "$renderers" --expect-history-marker || failures=1
done

timing main-first 'tray activation to AX panel content, fresh profile, after Providers settled' || failures=1
exit "$failures"
