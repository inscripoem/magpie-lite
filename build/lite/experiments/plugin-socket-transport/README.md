# Bun 响应迭代器的套接字传输试验

在同一个环回接收端上比较两条二进制通路。`iterator` 把原响应的迭代器送入一个单独的上传流。`socket` 直接等待原迭代器的分片，逐块写入 `Bun.connect`，短写时等待 `drain`，正常结束时等待接收端确认。两种模式都使用原版响应头和相同的夹具准入。试验只接受合成环回提供商。[实测及截断边界](../../../../docs/benchmarks/2026-12-03-linux/plugin-body-transport/README.md#直接写入内部套接字)

在仓库根目录使用 Go 1.26.8 和 Bun 1.4.2 重跑。准备程序先从现有正文传输补丁生成 overlay，再核对并修改发送端和两份复现工具。

```sh
work=$(mktemp -d /dev/shm/lite-socket.XXXXXX)
exp="$PWD/build/lite/experiments/plugin-socket-transport"
bun_path=/absolute/bun
python3 "$exp/prepare_socket.py" "$PWD" "$work/socket"
make -f Makefile.lite lite-assets
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -overlay "$work/socket/overlay.json" -o "$work/magpie" .
python3 "$work/socket/tools/verify_gateway.py" "$work/magpie" --bun "$bun_path" \
  --out "$work/gateway-parity.json"
python3 "$work/socket/tools/measure.py" "$work/magpie" --bun "$bun_path" \
  --transfer socket --concurrency 30 --trials 3 --settle 1 --out "$work/paired.json"
python3 "$work/socket/tools/measure.py" "$work/magpie" --bun "$bun_path" \
  --transfer socket --mode retain --concurrency 5 --trials 1 --settle 1 --out "$work/retained.json"
```

`--sse-buffers` 可以叠加独立的网关缓冲实验。以上配对的数据使用相同的原网关响应处理。Rust 试验复用生成的 `$work/socket/source/internal/plugin/host.js`。

`--graceful-errors` 生成源抛错时先写半关闭、等接收端消费已写分片的候选。在新的 overlay 目录生成并重编。运行 `verify_gateway.py` 时加 `--reference control`，直接对照原宿主帧。三平台的 `Lite plugin body contract` 工作流可选择 `socket` 来执行这一检查。

跟进上游时，在仓库根目录生成试合并报告，再依次试套用三个传输补丁。脚本从报告中指定的树解出相关文件，记录各阶段的源码摘要和套用结果。摘要变化需要审查，套用成功后仍需构建和运行插件行为测试。

```sh
python3 build/lite/upstream_trial.py upstream/main > upstream-trial.json
python3 build/lite/experiments/plugin-socket-transport/check_trial.py "$PWD" upstream-trial.json
```
