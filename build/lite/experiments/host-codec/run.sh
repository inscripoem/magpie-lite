#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ( $1 != build && $1 != measure ) ]]; then
  echo 'Usage: run.sh build|measure WORKDIR' >&2
  exit 2
fi
action=$1
mkdir -p "$2"
work=$(cd "$2" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
bun_bin=$(command -v "${LITE_PROBE_BUN:-bun}")
cd "$root"

if [[ $action == measure ]]; then
  sha256sum --status -c "$work/build-sha256.txt"
  exec python3 "$here/measure.py" "$root" "$work" --bun "$bun_bin" --out "$work/process.json"
fi

go_bin=$(command -v "${LITE_PROBE_GO:-go}")
rust_bin=$(command -v "${LITE_PROBE_RUSTC:-rustc}")
go_root=$("$go_bin" env GOROOT)
if [[ ! -s internal/gui/assets.zip ]]; then
  echo 'Generate the Lite asset zip with make -f Makefile.lite lite-assets first.' >&2
  exit 1
fi
python3 "$here/prepare.py" "$root" "$work"
"$go_root/bin/gofmt" -w "$work/host-go.go" "$work/host-rust.go"
"$rust_bin" --version --verbose > "$work/rust-version.txt"
"$rust_bin" --edition 2024 --crate-name litecodec --crate-type staticlib -O \
  -C panic=abort -C codegen-units=1 -C strip=debuginfo "$here/codec.rs" -o "$work/liblitecodec.a"

if python3 build/lite/verify.py --go "$go_bin" --bun "$bun_bin" --overlay "$work/control.json" \
    --report "$work/control-test" --run '^TestLiteWireAllocationBudget$' ./internal/plugin; then
  echo 'Expected the copying baseline to exceed the allocation budget.' >&2
  exit 1
fi
python3 - "$work/control-test/result.json" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text())
assert result["exit_code"] != 0
assert [r["test"] for r in result["failures"]] == ["TestLiteWireAllocationBudget", None], result
PY

tests='^Test(LiteWire|ChunkFrameReadsWithoutJSON|ReadBufHoldsAFrame|ReplyQueueRetainsOnePayload|HostStream|HostBodyCancelEndsAStalledRead|HostCancelAfterHeadStopsTheFetch|Flow(SlowReaderGetsTheWholeReply|CancelAfterHeadStopsTheVendor|TinyFramesStillArrive|BigReplyProd|EarlyCancellationStressStaysHealthy))'
for variant in go rust; do
  python3 build/lite/verify.py --go "$go_bin" --bun "$bun_bin" --overlay "$work/$variant.json" \
    --report "$work/$variant-test" --production-flow --run "$tests" ./internal/plugin
  python3 - "$work/$variant-test/result.json" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text())
assert result["skipped_tests"] == 0, result["skipped"]
assert result["passed_tests"] >= 36, result
PY
done

for variant in control go rust; do
  CGO_ENABLED=1 GOMAXPROCS=4 GOPROXY=off "$go_bin" build -p 4 -buildvcs=false \
    -trimpath -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
    -overlay "$work/$variant.json" -o "$work/magpie-$variant" .
done
sha256sum internal/gui/assets.zip "$work/magpie-control" "$work/magpie-go" "$work/magpie-rust" > "$work/build-sha256.txt"
