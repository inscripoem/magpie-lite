# Rust 与原 Bun 的 Chat 响应契约试验

用同两份原供应商插件、四份合成凭证和环回供应商，比较 Go `serve` 与 Rust 候选对外的 Chat Completions。`prepare-visible.py` 从精确的 graceful socket 源生成成功 SSE 响应头修正。`prepare-unary.py` 在其上生成非流式 Chat 聚合。两步各有独立的对照与源摘要，已有 30 并发测量继续使用原二进制。[实测与范围](../../../../docs/benchmarks/2026-12-03-linux/rust-plugin-gateway/chat-contract/README.md)

在仓库根目录使用 Linux amd64、Go 1.26.8、Rust 1.100.1、系统 `libjson-c.so.5` 和 Bun 1.4.2。将 `bun_path` 设为可执行的 Bun 路径。Go 对照沿用[插件正文传输试验](../plugin-body-transport/README.md)的 `serve` 构建，以原始 framed 模式启动。若已有确切对照，可直接把 `go_gateway` 设为其路径。

```sh
repo="$PWD"
target=build/lite/experiments/rust-chat-contract
base=build/lite/experiments/rust-plugin-gateway
socket=build/lite/experiments/plugin-socket-transport
transport=build/lite/experiments/plugin-body-transport
work=$(mktemp -d)
bun_path=$(command -v bun)
go_gateway="$work/go-gateway"

python3 -B "$transport/prepare.py" "$repo" "$work/go-overlay"
make -f Makefile.lite lite-assets
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -overlay "$work/go-overlay/overlay.json" -o "$go_gateway" .

python3 -B "$socket/prepare_socket.py" "$repo" "$work/bun-frozen"
python3 -B "$socket/prepare_socket.py" "$repo" "$work/bun-graceful" --graceful-errors
python3 -B "$base/prepare-socket.py" "$work/bun-frozen/source/internal/plugin/host.js" "$work/socket-src"
python3 -B "$base/prepare-half-close.py" "$work/socket-src" \
  "$work/bun-graceful/source/internal/plugin/host.js" "$work/graceful-src"
python3 -B "$target/prepare-visible.py" "$work/graceful-src" "$work/visible-src"
python3 -B "$target/prepare-unary.py" "$work/visible-src" "$work/unary-src"
gzip -dc internal/catalog/bundled/api.json.gz > "$work/catalog.json"

for variant in graceful visible unary; do
  MAGPIE_LITE_RUST_REPO="$repo" rustc --edition=2024 -C opt-level=2 \
    -C codegen-units=1 -C strip=symbols "$work/$variant-src/main.rs" -o "$work/$variant"
done

python3 -B "$target/differential.py" --repo . --go "$go_gateway" --rust "$work/graceful" \
  --candidate "$work/visible" --bun "$bun_path" --catalog "$work/catalog.json" --out "$work/headers"
python3 -B "$target/unary-diff.py" --repo . --go "$go_gateway" --rust "$work/unary" \
  --bun "$bun_path" --catalog "$work/catalog.json" --out "$work/unary-diff"
```

响应头步骤接触 `host.rs` 的 `ResponseHead` 和 `main.rs` 的公开响应头路径。聚合步骤接触同一入口的 `stream` 请求规范化、`host.rs` 的 unary `Accept`、`upload.rs` 的有界读取回调和 `json.rs` 的 JSON 字段替换。账号码表、会话选择和 Providers HTTP 路由由其他试验负责。将这些行为与 roster 及持久选账号层整合时，`main.rs` 的账号选择和发起 `fetch` 邻近同一个请求函数，需重新生成并验证两侧契约。当前生成器锁定已实测的独立源摘要。
