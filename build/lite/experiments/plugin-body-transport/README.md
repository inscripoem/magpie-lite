# 插件正文传输试验

Go 继续使用原版的供应商路由和 Bun 插件宿主。Bun 发出原版响应头，再将未消费的原始响应流通过内部二进制连接送给网关。请求的账号、插件回调、HTTP 供应商连接仍由原 Bun 宿主执行。连接限数值环回夹具，并以每次请求的一次性令牌关联。标准构建沿用原传输路径。

`iterator` 模式沿原版异步迭代器读取，上传端锁住试验创建的独立流。宿主拿到已经读取、克隆、重新包装或自定义读取的响应时，仍用原来的宿主协议。另有 `native` 模式，把原流交给 Bun 的原生上传。该方向的负载数据和锁状态差分单独保留。[实测记录](../../../../docs/benchmarks/2026-12-03-linux/plugin-body-transport/README.md)

在 Linux 仓库根目录用 Go 1.26.8、Bun 1.4.2 构建。`prepare.py` 核对原宿主文件并生成精确 overlay，实验复用同一个真实 Lite CLI 来做对照。

```sh
work=$(mktemp -d)
exp="$PWD/build/lite/experiments/plugin-body-transport"
python3 "$exp/prepare.py" "$PWD" "$work/overlay"
make -f Makefile.lite lite-assets
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -overlay "$work/overlay/overlay.json" -o "$work/magpie" .
python3 "$exp/verify_gateway.py" "$work/magpie" --bun /absolute/bun \
  --out "$work/gateway-parity.json"
python3 "$exp/measure.py" "$work/magpie" --bun /absolute/bun \
  --concurrency 30 5 --trials 3 --out "$work/paired.json"
```

`--mode retain --settle 3 --concurrency 5 --trials 1` 验证插件在请求完成后观察的状态。`--mode clone` 和 `--mode repack` 验证另一插件继续走原来的正文传输。`--go-limit 48MiB --concurrency 30` 将同一个 `iterator` 模式在默认 Go 设置与软上限下配对。

`--compare-to /absolute/baseline --transfer iterator` 在两个二进制上使用相同传输模式并交替运行。需要定位 Go 分配时可另外传入 `--heap-dir`。剖析在每轮采样结束后获取。

## SSE 缓冲复用

前面构建的 `magpie` 可用作对照。生成候选 overlay 并用相同构建参数编译，在两侧运行相同的 `iterator` 通路。

```sh
python3 "$exp/prepare.py" "$PWD" "$work/reuse" --sse-buffers
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -overlay "$work/reuse/overlay.json" -o "$work/magpie-reuse" .
python3 "$exp/measure.py" "$work/magpie-reuse" --compare-to "$work/magpie" \
  --bun /absolute/bun --concurrency 30 5 --trials 3 \
  --heap-dir "$work/heaps" --out "$work/reuse-paired.json"
python3 "$exp/verify_gateway.py" "$work/magpie-reuse" --bun /absolute/bun \
  --out "$work/reuse-gateway-parity.json"
```

定向 Go 回归使用同一候选 overlay，覆盖 `TestLiteSSEOwnership*`、`TestLiteSSEReadOnlyDecodingMatchesPinned`、`TestLiteBareBuffer*`、`TestLiteScan*`、`TestLiteLoop*`、`TestPluginStream*`、截断和流使用量。[测量与回归记录](../../../../docs/benchmarks/2026-12-03-linux/plugin-body-transport/README.md#sse-缓冲复用)

用两个实际插件分别比较响应字节、用量和晚发错误。等客户端读到首字节后，上游才发送末段。`--transfer` 须与两侧编译和启动时使用的同一传输模式一致。

```sh
python3 "$exp/compare_accounting.py" --baseline "$work/magpie" \
  --candidate "$work/magpie-reuse" --bun /absolute/bun --transfer iterator \
  --out "$work/reuse-accounting"
```
