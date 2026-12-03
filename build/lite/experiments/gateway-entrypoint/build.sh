#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# < 4 )); then
    printf 'Usage: bash %s REPO GO OVERLAYS BUILD_DIR [stock listener handler ...]\n' "$0" >&2
    exit 2
fi

probe_repo=$(realpath "$1")
probe_go=$(realpath "$2")
probe_maps=$(realpath "$3")
probe_build=$(realpath -m "$4")
shift 4
if (( $# == 0 )); then
    set -- stock listener handler
fi
if [[ "$probe_build" != /dev/shm/* || -e "$probe_build" ]]; then
    printf 'Use a new build directory under /dev/shm\n' >&2
    exit 2
fi

cd "$probe_repo"
probe_asset=internal/gui/assets.zip
test -f "$probe_asset"
mkdir -p "$probe_build/tmp"
cp "$probe_maps/source-hashes.json" "$probe_build/source-hashes.json"
{
    "$probe_go" version
    git rev-parse HEAD
    sha256sum "$probe_asset"
    printf '%s\n' 'GOOS=linux GOARCH=amd64 CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS= GOMAXPROCS=2' \
        '-p=2 -trimpath -buildvcs=false -tags=nogui,packedassets,grpcnotrace -ldflags=-s -w -X main.version=dev'
} > "$probe_build/build-provenance.txt"

for probe_variant; do
    case "$probe_variant" in stock|listener|handler) ;; *) exit 2 ;; esac
    printf 'Building %s\n' "$probe_variant"
    probe_overlay="$probe_maps/$probe_variant.json"
    sha256sum "$probe_overlay" >> "$probe_build/build-provenance.txt"
    env GOOS=linux GOARCH=amd64 CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS= GOMAXPROCS=2 \
        TMPDIR="$probe_build/tmp" GOTMPDIR="$probe_build/tmp" "$probe_go" build -p=2 -trimpath -buildvcs=false \
        -overlay="$probe_overlay" -tags='nogui packedassets grpcnotrace' \
        -ldflags='-s -w -X main.version=dev' -o "$probe_build/$probe_variant" .
    sha256sum "$probe_build/$probe_variant" >> "$probe_build/build-provenance.txt"
    "$probe_go" version -m "$probe_build/$probe_variant" > "$probe_build/$probe_variant.buildinfo.txt"
done
