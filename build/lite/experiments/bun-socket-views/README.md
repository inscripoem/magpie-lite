# Bun 套接字直接写入字节视图试验

在 Rust 网关的私有上传中，让 Bun 的同步套接字写入直接借用原生的 `Uint8Array`。实验保留每块 HTTP 数据的长度行、正文、结尾、部分写重试和 `drain` 等待。原始 Web Stream 迭代器、源站半关闭和确认消息均沿用现有路径。自定义视图和声明过额外访问器的视图仍走原 Buffer 路径。三组 Linux 30 并发对照均观察到峰值上升，原路径继续使用。[结果](../../../../docs/benchmarks/2026-12-03-linux/bun-socket-views/README.md)

沿用 [持久化账号试验](../rust-native-roster/README.md#带账号持久化与-chat-契约的候选) 的 `$work/combined/run.py`、`$work/combined-gateway`、`$work/catalog-sidecar`、Go 账号写入端及其他夹具输入。准备脚本核对宿主、Bun 1.4.2、目录和采样脚本的 SHA-256。可用 `$work/combined/run.py` 的 `--shortspan` 生成版复建采样器。以下两侧使用相同的 Rust 二进制、可见 Tk 窗口、账号文件与 Bun 启动器。只有加载的宿主源码不同。

```sh
experiment="$PWD/build/lite/experiments/bun-socket-views"
runner="$work/socket-views-runner"
adapters="$work/socket-views-adapters"
python3 -B "$experiment/prepare.py" "$work/catalog-sidecar" "$adapters"
python3 -B "$experiment/prepare-runner.py" "$work/combined/run.py" "$runner"
"$bun_path" "$experiment/socket-views-test.mjs" "$adapters"
python3 -B "$PWD/build/lite/experiments/rust-plugin-gateway/smoke-half-close.py" \
  --repo "$PWD" --binary "$work/combined-gateway" --bun "$adapters/views/fixture-bun" \
  --catalog "$work/catalog.json" --out "$work/socket-views-cutoff"
python3 -B "$runner/run.py" --repo "$PWD" --binary "$work/combined-gateway" \
  --bun "$adapters/control/fixture-bun" --bun-candidate "$adapters/views/fixture-bun" \
  --bun-exe "$bun_path" --catalog "$work/catalog.json" --socket-host "$fixed_host" \
  --xvfb "$xvfb_path" --ui-executable "$work/combined/ui/native/wish-probe" \
  --account-seed-go "$go_account_seeder" --trials 3 --out "$work/socket-views-paired"
python3 -B "$experiment/summarize.py" "$work/socket-views-paired" "$adapters"
```

差分先以确定性的短写、零写、回压、截断和取消验证私有线协议，再由 Bun 1.4.2 的实际环回套接字验证 view 范围。截断的网关用例验证三个完整 SSE 事件、原错误、一个结束事件和两提供商的后续恢复。配对运行核验每轮的实际账号、每条流的正文、结束事件、索引采用和持久化切换。[功能记录](../../../../docs/benchmarks/2026-12-03-linux/bun-socket-views/socket-views-test.jsonl) · [真实截断](../../../../docs/benchmarks/2026-12-03-linux/bun-socket-views/cutoff.json)
