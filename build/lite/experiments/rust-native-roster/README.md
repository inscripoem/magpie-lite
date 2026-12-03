# 可见 Providers 窗口的 30 并发试验

复用 Rust 套接字夹具和 C/Tk Providers 名单。Rust 从实际 Bun 插件读取模型、账号和标签。窗口与请求使用同一个会话的活动账号。每轮通过原生控件切换账号，从独立会话回读，再由供应商夹具确认下一条真实 Bun 请求的凭证。此试验使用合成账号和环回连接，默认只保存当前会话的选择。[实测记录](../../../../docs/benchmarks/2026-12-03-linux/rust-native-roster/README.md)

按 [Rust 截断试验](../rust-plugin-gateway/README.md#截断时交付完整事件)生成 `$work/half-close-src` 和 `$fixed_host`。依赖包括 Bun 1.4.2、Rust 1.100.1、系统 json-c、[原生名单](../native-provider-roster/README.md)所需的 Tcl/Tk 和 curl、Xvfb 与 xwininfo。

```sh
exp="$PWD/build/lite/experiments/rust-native-roster"
catalog_exp="$PWD/build/lite/experiments/bun-catalog-index"
xvfb_path=/absolute/Xvfb
python3 "$exp/prepare.py" "$PWD" "$work/half-close-src" "$work/combined" --shortspan
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/combined/gateway/main.rs" -o "$work/roster-gateway"
bash "$work/combined/ui/native/build.sh"
"$bun_path" "$catalog_exp/prepare-host.mjs" "$fixed_host" \
  3b4ded79b8a0debd63d8d8315062ea4bf8d4e62598d39f83334127d146b7e812 \
  "$work/catalog.json" "$work/catalog-sidecar" "$bun_path"
"$bun_path" "$catalog_exp/test-lifecycle.mjs" "$work/catalog-sidecar/host.js"
python3 "$work/combined/run.py" --repo "$PWD" --binary "$work/roster-gateway" \
  --bun "$work/catalog-sidecar/fixture-bun" --bun-exe "$bun_path" --catalog "$work/catalog.json" \
  --socket-host "$fixed_host" --xvfb "$xvfb_path" --ui-executable "$work/combined/ui/native/wish-probe" \
  --out "$work/native-paired" --mode control --mode indexed --trials 3
python3 "$catalog_exp/summarize-visible.py" "$work/native-paired" \
  --adapter "$work/catalog-sidecar" --trace-file "$work/catalog-sidecar/indexed.jsonl" \
  --out "$work/native-verified.json"
```

采样器先发现进程关系，再顺序读取 Rust、Bun 和 Tcl/Tk 的 `/proc` PSS。Xvfb 另行记录。每轮确认窗口保持可见。准备程序核对输入与生成文件的 SHA-256。[源码摘要](source-inputs.json)

## 带账号持久化与 Chat 契约的候选

沿用上面的 `$work/combined` 和 `$work/catalog-sidecar`。从同一版 `$work/half-close-src` 分别生成账号和 Chat 试验。组合脚本核对两份已验证的输入摘要，保留两边的 JSON 处理、按当前账号路由和非流式聚合，明确处理模块声明的共同修改。[账号往返复现](../rust-account-selection/README.md) · [Chat 差分复现](../rust-chat-contract/README.md)

```sh
chat_exp="$PWD/build/lite/experiments/rust-chat-contract"
account_exp="$PWD/build/lite/experiments/rust-account-selection"
go_account_seeder=/absolute/go-magpie
python3 "$account_exp/prepare.py" "$work/combined/gateway" "$work/accounts-src"
python3 "$chat_exp/prepare-visible.py" "$work/half-close-src" "$work/headers-src"
python3 "$chat_exp/prepare-unary.py" "$work/headers-src" "$work/chat-src"
python3 "$exp/compose-chat.py" "$work/half-close-src" "$work/accounts-src" "$work/chat-src" "$work/combined-src"
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 -C codegen-units=1 \
  -C strip=symbols "$work/combined-src/main.rs" -o "$work/combined-gateway"

trace_file="$work/catalog-sidecar/indexed.jsonl"
trace_start=0
if test -f "$trace_file"; then trace_start=$(wc -l < "$trace_file"); fi
python3 "$work/combined/run.py" --repo "$PWD" --binary "$work/combined-gateway" \
  --bun "$work/catalog-sidecar/fixture-bun" --bun-exe "$bun_path" --catalog "$work/catalog.json" \
  --socket-host "$fixed_host" --xvfb "$xvfb_path" --ui-executable "$work/combined/ui/native/wish-probe" \
  --account-seed-go "$go_account_seeder" --mode indexed --mode persisted --trials 3 --out "$work/persistence-paired"
tail -n "+$((trace_start + 1))" "$trace_file" > "$work/persistence-index.jsonl"
python3 "$catalog_exp/summarize-visible.py" "$work/persistence-paired" \
  --adapter "$work/catalog-sidecar" --trace-file "$work/persistence-index.jsonl" \
  --compare-persistence --out "$work/persistence-verified.json"
```

Go 先写一份真实 `logins.json`，退出后再开始成对测量。每个启用持久化的轮次复制这份账号记录。切换发生在 30 条流完成后，验证实际 Bun 请求使用新凭证，并检查磁盘上的活动账号及原 Go 文件备份。重启和非流式差分用同一组合二进制另行运行。[对照结果与逐轮样本](../../../../docs/benchmarks/2026-12-03-linux/rust-native-roster/persistence-paired/README.md)
