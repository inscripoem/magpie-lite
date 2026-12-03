# Rust 与原版 Bun 插件宿主的试验

这是 Linux amd64 的独立夹具程序。Rust 启动原版 `host.js`、`opens.js` 和 `pi.js`，通过原始宿主帧执行插件初始化、模型加载、请求、流量额度和取消。它仅接受锁定的合成插件、账号、环回上游和临时配置。端点覆盖本次基准使用的模型列表和流式 Chat Completions。用量数据库、其他 API、原生窗口及迁移功能尚未接入。[同负载结果](../../../../docs/benchmarks/2026-12-03-linux/rust-plugin-gateway/README.md)

从仓库根目录运行，使用 Rust 1.100.1、可链接的系统 `libjson-c`、Bun 1.4.2 和 Go 1.26.8 构建的同一版 Magpie `serve`。对照的 Go 二进制按[传输试验](../plugin-body-transport/README.md)构建，以默认传输进入测量。

```sh
exp="$PWD/build/lite/experiments/rust-plugin-gateway"
work=$(mktemp -d /dev/shm/lite-rust-gateway.XXXXXX)
sha256sum -c "$exp/source.sha256"
gzip -dc internal/catalog/bundled/api.json.gz > "$work/catalog.json"
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$exp/main.rs" -o "$work/magpie-rust"
python3 "$exp/compare-framed.py" --repo "$PWD" --go-gateway /absolute/magpie-stock \
  --rust-gateway "$work/magpie-rust" --catalog "$work/catalog.json" \
  --bun /absolute/bun --out "$work/paired"
```

三轮各跑一对 30 并发，使用相同的响应正文、慢读、两份插件和四份合成账号配置。原版在第一份插件上始终使用主账号，初版 Rust 轮转它的三个合成账号。这份差异保留在测量记录里。

## 同一 Rust 二进制的套接字传输

生成 [Bun 套接字试验](../plugin-socket-transport/README.md)的确切宿主脚本。此 Rust 版本在两种传输模式下使用同一脚本、同一份二进制和与实测 Go 一致的主账号选择。

```sh
bun_path=/absolute/bun
python3 "$PWD/build/lite/experiments/plugin-socket-transport/prepare_socket.py" "$PWD" "$work/bun-socket"
socket_host="$work/bun-socket/source/internal/plugin/host.js"
python3 "$exp/prepare-socket.py" "$socket_host" "$work/socket-src"
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/socket-src/main.rs" -o "$work/magpie-rust-socket"
python3 "$exp/smoke.py" --repo "$PWD" --binary "$work/magpie-rust-socket" \
  --bun "$bun_path" --catalog "$work/catalog.json" --out "$work/socket-smoke" --socket
python3 "$exp/compare-socket.py" --repo "$PWD" --binary "$work/magpie-rust-socket" \
  --bun "$bun_path" --catalog "$work/catalog.json" --socket-host "$socket_host" \
  --out "$work/socket-paired"
```

若需要复测 Bun 参数，额外传 `--smol-bun /absolute/bun-launcher`。该启动器在收到 `run` 子命令时运行同一个 Bun 的 `run --smol`，原样转发其余参数。两侧均启用套接字传输。

## 截断时交付完整事件

在上一节生成的 `$work/socket-src` 基础上，使用已经修正写半关闭的宿主脚本。Rust 候选等待原始 Bun 错误并保留完整 SSE，丢弃最后的半事件。128 KiB 残段上限及 10 秒的请求读等待都属于这个合成夹具。

```sh
python3 "$PWD/build/lite/experiments/plugin-socket-transport/prepare_socket.py" \
  "$PWD" "$work/bun-fixed" --graceful-errors
fixed_host="$work/bun-fixed/source/internal/plugin/host.js"
python3 "$exp/prepare-half-close.py" "$work/socket-src" "$fixed_host" "$work/half-close-src"
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/half-close-src/main.rs" -o "$work/magpie-rust-fixed"
python3 "$exp/smoke-half-close.py" --repo "$PWD" --binary "$work/magpie-rust-fixed" \
  --bun "$bun_path" --catalog "$work/catalog.json" --out "$work/truncated-socket" --long
python3 "$exp/smoke-half-close.py" --repo "$PWD" --binary "$work/magpie-rust-fixed" \
  --bun "$bun_path" --catalog "$work/catalog.json" --out "$work/truncated-framed" --framed
python3 "$exp/compare-socket.py" --repo "$PWD" --binary "$work/magpie-rust-fixed" \
  --bun "$bun_path" --catalog "$work/catalog.json" --socket-host "$fixed_host" \
  --out "$work/fixed-paired"
```
