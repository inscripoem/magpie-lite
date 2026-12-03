#!/usr/bin/env bash
set -euo pipefail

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

for case in main-first default-tray direct-panel history-panel history-window-tray history-lightweight; do
  renderers=1
  if [ "$case" = history-panel ]; then
    renderers=2
  fi
  native "$candidate" "$case" "$case" "$renderers" --expect-history-marker || failures=1
done
exit "$failures"
