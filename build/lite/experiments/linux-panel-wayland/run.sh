#!/usr/bin/env bash
set -euo pipefail

control=$(realpath "$1")
candidate=$(realpath "$2")
bun=$(realpath "$3")
checks=$(realpath -m "$4")
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$checks"
sessions=$(mktemp -d)
trap 'rm -rf -- "$sessions"' EXIT

failures=0
for variant in control candidate; do
  status=0
  runtime="$sessions/$variant"
  mkdir -m 700 "$runtime"
  env -u DISPLAY -u XAUTHORITY -u WAYLAND_DISPLAY -u SWAYSOCK \
    XDG_RUNTIME_DIR="$runtime" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=sway LC_ALL=C.UTF-8 \
    timeout -k 5s 100s dbus-run-session -- /usr/bin/python3 "$here/check.py" "${!variant}" --bun "$bun" \
      --out "$checks/$variant" > "$checks/$variant.log" 2>&1 || status=$?
  printf '%s exited %s\n' "$variant" "$status"
  tail -n 100 "$checks/$variant.log"
  if [ "$status" -ne 0 ]; then
    failures=1
    for name in result.json sway.log app.log watcher.jsonl draft-input.json wtype.log; do
      if [ -f "$checks/$variant/$name" ]; then
        tail -n 100 "$checks/$variant/$name"
      fi
    done
  fi
done
exit "$failures"
