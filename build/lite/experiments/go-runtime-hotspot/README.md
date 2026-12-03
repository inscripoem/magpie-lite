# 正式 Go/Bun 路径的裸错误输出缓冲

这个试验复用正式 Go 网关及原 Bun 插件宿主，只改变 `bareErrorReader.Read` 如何消费自己已判定的输出。没有改供应商、插件协议、JSON 判断、备份、设置或同步格式，也没有把先前的二进制/套接字传输候选加进来。仓库 `internal/` 与默认构建保持原样，候选由精确 Go overlay 编译。

八对正式负载的结果不支持采用：五对峰值更高，配对差中位数为 +4.47 MB，CPU 与合并延迟也变差。所有轮次及负结果见[完整八对记录](evidence/2026-12-03/README.md)。候选不进入生产。

## 来源与可证伪假设

当前 [`sse_bare.go`](../../../../internal/gateway/sse_bare.go) 的 `bareErrors` 适配器供直通、翻译、使用量观察和预先保持的 SSE 读取共用。它把可能的裸 JSON 错误转换成原有 data 事件，其他字节照原样通过。原版每次输出消费完都会把 `out` 置 nil，下一批正常 SSE 再次分配输出缓冲。输入端还会复制到 `in`，本轮保留该行为。

[此前真实 CLI 的剖析](../../../../docs/benchmarks/2026-12-03-linux/plugin-body-transport/stock-30.heap.pb.gz) 中，`bareErrorReader.judge` 累计平面分配约 0.44 GiB，占 9.73%。它属于旧的 iterator 传输试验，只用于发现代码热点，不能当作这次正式 framed 路径的内存或延迟基线。也不能把整个 `Read` 的分配都算成输出端收益。

候选给输出增加消费偏移 `sent`。消费完后，容量不超过 64 KiB 时复用同一个私有缓冲，超过时仍释放。没有输入切片借用，没有跨请求池，没有 JSON 快速解析分支。保留缓冲的代价是每个仍被保留的 reader 最多增加 64 KiB 输出容量；累计分配减少不代表进程树峰值一定降低。

`prepare.py` 只接受源摘要 `593eb7d2ba1287018a6b55d92a06a3af2583e37e702c94fffca958691c11a607`，上游改动后必须重新审查。它生成同二进制的原版/复用选择、原版完整源码的符号重命名副本，以及没有试验选择器的最小 `production.patch` 供审查。所有文件留在输出目录，补丁不应用到工作区。

## 函数契约

- 下一次底层读取前，已经判定的输出必须全部交付。部分输出保留同一字节顺序。
- 输入所有权、裸 JSON 收集、1 MiB 探测上限、错误格式、空行分隔和部分行判断保持原样。
- 每次调用的 `n`、错误值及错误文字、底层读取次数与原版相同，包括零长 Read 和底层同时返回数据与错误。
- `Read` 复制到调用方提供的缓冲。调用方保留或覆盖此前缓冲，都不能影响未读输出；后续读取也不能修改调用方保留的内容。
- 复用范围只限 reader 自己的输出容量。大错误输出消费完后不得新增大容量持有。

## 功能检查

Go 1.26.8、Bun 1.4.2、Linux 的最终功能源在独立目录 `lite-go-bare-output-v2` 实际编译并运行。差分 oracle 来自完整原版文件的机械符号重命名；控制路径和候选同样调用实际 JSON/错误辅助函数。`judge`、`settle`、`release` 和所有输入处理保持原始代码。

13 种标准 Reader 组合包括 bytes/string、OneByte/Half、DataErrReader、带 EOF 或指定错误的 MultiReader，以及固定 7/31/32767/32768/32769 和随机源切分。99 组小/随机语料与 64 KiB、1 MiB 两边边界逐次比较字节、n/error、错误文字及底层读取次数；消费端也使用含零长读取的随机尺寸，并保留和覆盖调用方缓冲。

- 差分与容量/分配检查实际通过 1,453 项测试事件，无失败或跳过。
- 对应上游网络/流测试实际通过 30 项事件，无失败或跳过。包括真实 Bun 的 JSON/SSE 24 MiB 快速与限速回复、阻塞客户端共存、裸错误和 Gemini relay、截断、晚发错误与字节上限。
- 合并的 `-race` 检查通过 1,483 项事件，无失败或跳过。
- 约 2.10 MB SSE 的定向分配检查从原版 477 次降为候选 74 次；八个已读完大裸错误 reader 的保留堆与原版相当。这些不是整程序资源测量。

三个结束后的原始结果与完整 Go JSON 日志已归档到 [functional/](evidence/2026-12-03/functional)。正式资源配对完成后并未显示稳定的整树资源收益，局部分配改善不能代替该验收。

## 重放

```sh
repo="$PWD"
exp="$repo/build/lite/experiments/go-runtime-hotspot"
go_path=/absolute/go
bun_path=/absolute/bun
work=/absolute/new-trial-directory

python3 -B "$exp/prepare.py" --repo "$repo" --out "$work" --go "$go_path"
python3 -B build/lite/verify.py --go "$go_path" --bun "$bun_path" \
  --overlay "$work/overlay.json" --report "$work/contracts" \
  --run '^TestLiteBareOutput' ./internal/gateway
python3 -B build/lite/verify.py --go "$go_path" --bun "$bun_path" \
  --overlay "$work/overlay.json" --report "$work/network" \
  --run '^Test(BareErrorLineIsAnEvent|BareErrorsHoldsNothingElse|AntigravityBareErrorIsTheVendors|GeminiRelayBareError|PluginStreamLargeReplies|PluginStreamStalledClientKeepsOtherRequestsMoving|StreamCutSaysConnection|StreamCutBeforeContentTriedAgain|LateStreamErrorNotKept|StreamErrorSaysItPasses|GroupLastFailureInStreamSaysItPasses|StreamedByteCapSaysRequestTooLargeToPi|StreamErrorByteCapInEveryShape|BusyRelaySaysItPasses|GroupBusyRelaySaysItPasses|RecentCallReleasesDeferredObserverMask)$' \
  ./internal/gateway
```

对相同选择表达式另加 `--race` 检查竞态。现有 `verify.py` 使用临时 HOME、固定 Go 缓存、显式 Bun 和子进程清理。不要与其他完整套件或资源采样并行。

## 正式资源配对方案

编译一个同源 CLI，使用原 framed 宿主和两个实际 fixture 插件、四个合成凭据槽。候选选择器只在显式 `MAGPIE_LITE_GO_BARE_OUTPUT` 为 control/reuse、新建 benchmark HOME、0600 标记文件及数值环回供应商同时成立时启用。开始前写出接受模式与实际 PID，采样器逐次核对。普通启动不选择复用。

`measure.py` 调用原 `benchmark.py` 的真实 `serve` 流程，两种模式使用完全相同的可执行文件、Bun、插件和上游。每轮新进程，三轮顺序 control/reuse、reuse/control、control/reuse。每轮 30 并发，每条 4 MiB，16 KiB 慢读间隔 5 ms；原校验器核对全部正文摘要、1,024 个内容事件、结束标记及两插件实际凭据数量。

采集每个时刻完整 Go+Bun 进程树的 PSS/RSS、CPU、启动与每请求首字节/完成延迟，保留所有进程样本。Go heap 可在负载采样结束后另外采，强制 GC 不会降低负载峰值。先功能检查、再独占测量，优先报告整树峰值、最大值和各轮原始结果；收益或负结果均保留。Linux 无窗夹具不证明原生窗口或全部真实供应商已经验收。

```sh
# 重放时先使用已验证的 Lite assets，构建只写新目录。
build_work=/absolute/new-build-directory
verified_assets=/absolute/verified-best-assets.zip
python3 -B "$exp/build.py" --repo "$repo" --go "$go_path" \
  --assets "$verified_assets" \
  --assets-sha256 741af8f9ceaa6070b6304279ab19b40369d2ef52fdac6e82a07fc3316aa9a5d9 \
  --functional-lock "$work/source-lock.json" --out "$build_work"
binary_sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["binary"]["sha256"])' "$build_work/build-source-lock.json")
python3 -B "$exp/measure.py" --binary "$build_work/magpie" --binary-sha256 "$binary_sha" \
  --bun "$bun_path" --concurrency 30 --trials 3 --heap --out "$build_work/paired"
```

已冻结记录在首三对后预先固定追加五对，使用同一 binary、Bun、环境和参数，另存新目录。没有重跑或只保留有利轮次。实际路径与顺序保留在构建锁、追加前声明和两批原始 JSON 中。
