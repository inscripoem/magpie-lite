#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 ]]; then
  printf 'usage: %s MAGPIE_REPO GO_BINARY NEW_BINARY\n' "$0" >&2
  exit 2
fi
repo=$(realpath -- "$1")
go_bin=$(realpath -- "$2")
output=$(realpath -m -- "$3")
upstream=b6c843dbad7029f16d0d74a994b7c490b2299e10
expected_tree=5887893042235ec9ab2d9abc9e150eb46c96e9cc
[[ ! -e "$output" && -d "$(dirname -- "$output")" ]]
[[ $(git -C "$repo" rev-parse "$upstream^{tree}") == "$expected_tree" ]]
[[ $("$go_bin" version) == 'go version go1.26.8 linux/amd64' ]]
work=$(mktemp -d "${TMPDIR:-/tmp}/lite-b6-build.XXXXXX")
trap 'rm -r -- "$work"' EXIT
mkdir "$work/src" "$work/tmp"
git -C "$repo" archive "$upstream" | tar -x -C "$work/src"
cd "$work/src"
export TMPDIR="$work/tmp" GOTOOLCHAIN=local GOPROXY=off CGO_ENABLED=0 GOMAXPROCS=3
printf 'source_commit=%s\nsource_tree=%s\n' "$upstream" "$expected_tree"
"$go_bin" version
sha256sum internal/plugin/{host,opens,pi}.js internal/plugin/testdata/fake/index.js
"$go_bin" run -p 2 ./build/assetpack internal/gui/assets internal/gui/assets.zip
sha256sum internal/gui/assets.zip
"$go_bin" build -p 2 -mod=readonly -trimpath -buildvcs=false -tags 'nogui packedassets grpcnotrace' \
  -ldflags "-s -w -X main.version=${upstream:0:9}" -o "$work/magpie-b6" .
"$go_bin" version -m "$work/magpie-b6"
chmod 0700 "$work/magpie-b6"
mv -T -- "$work/magpie-b6" "$output"
"$output" -v
sha256sum "$output"
