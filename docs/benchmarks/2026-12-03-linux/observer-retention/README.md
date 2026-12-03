# 请求正文导出后的内存

Linux/amd64，Go 1.26.8，Bun 1.4.2，`GOMAXPROCS=4`。对照为 Lite `acf6b05906b5b14b3a2a0951661080590d339d66`。候选在相同源码和前端包上，只在 `record` 的副本中清除 `maskIn`。两边使用相同的 CLI 构建参数和同一个 Bun。候选的 `internal/gateway/gateway.go` SHA-256 是 `e54de56620251530668c9e14a6e269f6db258a9ad60e1a2682a8cd60a582066e`。

两个本地插件提供商各自通过一条显式按原文转发的路由接收 2 MiB 合成提示词，返回 4 MiB SSE 文本。启用 OTLP 正文预览和一个合成脱敏词。记录归档单独由 Go 测试覆盖。夹具逐个校验上游收到的正文 SHA-256、使用的插件账号、流的正文 SHA-256、SSE 结束标志以及 OTLP 的脱敏请求和响应预览。完整配对包含 210 条负载请求和 24 条预热请求，234 条均通过。采样范围为 CLI、Bun 和它们的子进程。夹具服务器在树外。第一对 30 并发的采样可能与另一个浏览器任务短时重叠，各次结果保留在原始数据中。

| 并发 | 峰值 PSS | 完成后 30–40 秒 PSS | GC 后存活 Go 堆 | 负载采样 CPU |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 331.21 → 336.12 MiB | 197.63 → 179.73 MiB | 48.83 → 33.30 MiB | 7.38 → 6.19 s |
| 30 | 820.23 → 816.61 MiB | 288.51 → 216.06 MiB | 128.26 → 57.84 MiB | 36.30 → 35.30 s |

每项取三次同并发运行的中位数，PSS 和 CPU 来自负载阶段或所列空闲阶段，强制 GC 只在 PSS 采样结束后运行。30 并发的三次请求后 PSS 分别为 287.11 → 218.67、293.18 → 216.06、288.51 → 212.86 MiB。采样峰值和延迟有轮次波动。一次关闭正文导出的 5 并发对照中，两边仍发出 trace，均未导出正文，GC 后存活堆为 28.70 → 28.73 MiB。

`laterMasked` 在延迟脱敏完成后仍持有完整脱敏正文。故障是 Recent calls 与归档入队的 `Call` 副本继续持有它。保留用于请求日志的 256 KiB 预览，同时让原调用继续给导出者构造需要的正文。第一对 30 并发 Go 堆样本中，`bytes.growSlice` 的 67.98 MiB 在对照中来自这条延迟脱敏链。[对照堆](retained-2mib-30-1-control.pb.gz) · [候选堆](retained-2mib-30-1-candidate.pb.gz) · [完整配对](paired.json) · [正文导出关闭对照](bodies-off.json)

两个回归用例在对照复现多余引用。候选的普通和 race 运行均通过 9 个顶层测试和 14 个子用例，覆盖取消、预览、完整脱敏导出和后台归档。[对照复现](regression-control.txt) · [候选普通测试](regression-candidate.txt) · [候选 race](regression-race.txt)

## 重跑

在同一台 Linux 机器使用独立工作树编译对照和候选。两边都使用相同 Go 工具链并生成 Lite 前端包。对照源码为上文提交，候选应匹配上文网关文件摘要。

```sh
make -f Makefile.lite lite-assets
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -o /absolute/binary .
```

```sh
python3 build/lite/experiments/observer-retention/measure.py \
  --control /absolute/control --candidate /absolute/candidate --bun /absolute/bun \
  --size 2097152 --concurrency 30 5 --trials 3 --settle 40 --out /absolute/results/paired.json
```
