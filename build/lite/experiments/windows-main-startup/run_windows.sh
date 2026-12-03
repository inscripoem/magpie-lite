#!/usr/bin/env bash
set -euo pipefail

test "${RUNNER_OS:-}" = Windows
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test "${GITHUB_ACTIONS:-}" = true
repo=$(cd -- "$1" && pwd)
destination=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().as_posix())' "$2")
bun="$3"
scope="${4:-checks}"
[[ "$scope" = checks || "$scope" = paired ]]
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir "$destination"
python "$here/prepare.py" "$repo" "$destination/overlay"

cd "$repo"
go mod download
python build/lite/compat.py check
make -f Makefile.lite lite-desktop LITE_VERSION=dev
cp dist/magpie-windows-amd64.exe "$destination/control.exe"
assets_sha=$(sha256sum internal/gui/assets.zip | cut -d' ' -f1)
export GOFLAGS="-overlay=$destination/overlay/overlay.json"
make -f Makefile.lite lite-desktop LITE_VERSION=dev
unset GOFLAGS
cp dist/magpie-windows-amd64.exe "$destination/candidate.exe"
test "$(sha256sum internal/gui/assets.zip | cut -d' ' -f1)" = "$assets_sha"
{
  printf 'Lite=%s\n' "$(git rev-parse HEAD)"
  printf 'runner=%s/%s %s %s\n' "$RUNNER_OS" "$RUNNER_ARCH" "${ImageOS:-unknown}" "${ImageVersion:-unknown}"
  go version
  node --version
  "$bun" --version
  go version -m "$destination/control.exe" "$destination/candidate.exe"
  sha256sum "$destination/control.exe" "$destination/candidate.exe" "$bun" internal/gui/assets.zip
} > "$destination/build.txt"

python "$here/native_tests.py" --repo "$repo" --overlay "$destination/overlay/overlay.json" --out "$destination/go"
python "$here/check_tray.py" --repo "$repo" --binary "$destination/control.exe" --bun "$bun" \
  --out "$destination/control" --control
python "$here/check_tray.py" --repo "$repo" --binary "$destination/candidate.exe" --bun "$bun" \
  --out "$destination/candidate"
if [ "$scope" = paired ]; then
  python "$here/measure.py" --repo "$repo" --control "$destination/control.exe" --candidate "$destination/candidate.exe" \
    --bun "$bun" --out "$destination/paired"
fi
