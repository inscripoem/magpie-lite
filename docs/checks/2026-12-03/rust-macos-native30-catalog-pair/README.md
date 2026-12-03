# macOS 原生名单窗口的目录索引配对

[已完成运行](https://github.com/inscripoem/magpie-lite/actions/runs/47072185189)来自 `6edf1889b1ebb406d0e306c1003fb4637ece7e0a`，六轮按 raw/indexed、indexed/raw、raw/indexed 交错执行。ZIP 的字节数、SHA-256 和 CRC，以及 exact HEAD、运行辅助源码、实际 Mac Bun 和生成的 host/manifest 摘要已独立复核。[产物身份](artifact.json) · [逐项验证](verification.json) · [原始汇总](native-providers-30-catalog-pair/summary.json)

| 目录读取 | 三轮 footprint 峰值 MB | 峰值中位 MB | 最大峰值 MB |
| --- | --- | ---: | ---: |
| raw 完整 JSON | 127.75、125.65、122.02 | 125.65 | 127.75 |
| indexed 按提供商读取 | 124.64、124.15、96.06 | 124.15 | 124.64 |

两侧峰值中位仅相差 1,507,072 字节，约 1.20%。indexed 的中位与最大值均超过 100,000,000 字节参考线。一次 96.06 MB 不能说明已稳定达标。索引确实使 Bun 闲时中位从约 29–31 MB 降至 16–17 MB，负载期间的 Bun 中位从约 33 MB 降至 20–26 MB，但前两轮 indexed 的 Bun 仍在负载开始约 0.2–0.4 秒出现约 83 MB 的尖峰。此时 Rust 约 4.5–4.7 MB，Python/Tk 约 36 MB。

范围是 macOS 26.7.2 arm64 上的 Rust 组合网关、Bun 1.4.2 和 Python/Tk Providers 名单窗口，以及应用拥有的全部后代。这个名单夹具不包含完整上游前端。Python/Tk 解释器计入总和，系统共享 WindowServer 不计入。指标是 `proc_pid_rusage` 的 `ri_phys_footprint` 之和，resident bytes 单独保留，不能与 Linux PSS 直接互换。

raw/indexed 使用相同的 Rust、实际 Mac Bun、适配 host、启动器和完整目录。唯一模式选择是每轮隔离 HOME 中的布尔 marker。[准备日志](native-providers-30-catalog-pair/catalog-prepare.log)核对了 326 个提供商及目录摘要；快照在应用启动和采样之外生成。它复用 Bun 的原始 JSON 快照与字节范围读取格式，和另一个 Go 冷准备微实验是不同实现。[实际 Mac 生命周期检查](native-providers-30-catalog-pair/catalog-lifecycle.log)通过；[原始索引接受日志](native-providers-30-catalog-pair/catalog-adapter/indexed.jsonl)的三条记录逐一绑定对应整轮全部样本中的唯一实际 Bun PID，raw 组没有接受记录。

六轮共 180 条计分流，另有 18 条预热或切号后流。每条计分流包含 4 MiB 文本、1,024 个内容事件、一次 finish 和一次 DONE，正文 SHA-256 全部匹配。每轮两个仓库夹具插件各使用主凭证 15 次，随后实际 ComboboxSelected 事件和 Button.invoke 切换账号，独立 API 和真实 Bun 请求确认新凭证，磁盘选择及上一代备份断言通过。每轮 33 次上传正常结束。负载前、负载后和切号后均有 Aqua 状态与独立 CoreGraphics 可见窗口证据，没有声称物理鼠标输入。原始账号临时目录已在退出时删除。

原始样本保留逐进程 PID、出生时间、实际映像、footprint、resident 与原始 CPU ticks。采样器在读取前后核对完整进程树、根映像和实际 Bun 身份；独立复核重新计算了全部总和、峰值及两组摘要。**这是顺序采样峰值，不是连续最大值。** 六轮最大相邻采样间隙分别为 250.52、260.27、603.27、257.30、260.13、257.04 ms，名义采样等待为 100 ms 加实际工作及调度时间。第二轮 indexed 有 603.27 ms 间隙；第三轮 indexed 的 96.06 MB 也不能排除未捕获的短峰。旧样本没有经过插值或补写。

CPU 单位在这次真实 Mac 运行中验证通过。本机 Mach timebase 为 125/3，约 200 ms 的进程 CPU 忙循环对应 4,801,289 ticks，转换为 200.053708 ms；`process_time_ns` 前后读数给出 200.009–200.103 ms 区间，`getrusage` 为 200.046 ms。原始 ticks、比率、两种时钟和容差均在汇总中；所有样本的 tick→纳秒和每阶段 CPU 差值已独立复算。[固定 XNU 头文件及赋值链](cpu-time-sources.json)是参考来源，不表示 runner 内核与该源码版本相同。[前一次 stock 报告](../rust-macos-native30-stock/README.md)的旧 CPU 秒没有被追溯改写。

这里保留原始产物中的结果、样本、事件、接受日志和生成输入摘要，字节不变。`index-pins.json` 和 `cpu-time-sources.json` 取自 exact commit 并与原汇总摘要核对。6,700,501 字节的完整目录快照在可下载 Actions ZIP 中；仓库的 bundled gzip 解压后已有同样字节，因此未在 docs 再重复存储。[夹具与复现](../../../../build/lite/experiments/rust-macos-native30/README.md)

## 对两版 host 的只读定位

对已核对 SHA 的 portable `3b4ded79…` 和 B6 `be1178a2…` 做了完整源码比较，没有启动新负载，也没有修改已提交代码。`sendForFetch`、原始 body 身份检查、`uploadSocketResponse`（包括 `writeAll`）、`uploadResponse` 和 `fetchAs` 的对应字节完全相同。[块摘要与原始行号](host-comparison.json) · [完整差异](host-diff.patch)

两版只在 `info` 和 `providers` 的显式 refresh、only/with/ask、quiet 行为上有差异，没有收紧 streaming 的 Buffer 或 await 作用域。因此没有证据支持“只换 B6 host 就能消除 Mac 尖峰”。Linux B6 的结果还来自不同平台的 Bun 映像、一个已安装插件与两个账号，且无 Python/Tk 窗口，不能把差值归因于这个 host 版本。

共同路径的具体可疑点是：`uploadFetch` 保存原始 native body；`fetchAs` 持有 Response 并等待 head 控制消息后才开始上传；socket 路径每次保留整个源 `chunk`/`bytes`，直至块头、全部字节、尾换行都写完，部分写入还会等待 drain。它没有显式的 userland 全文队列，但也没有限制 Bun 原始 yield 的块长。Rust 接收端用 16 KiB 临时缓冲逐段转发，并不能反向证明 Bun 的 upstream/native 队列或整个已产出 backing 同样只有 16 KiB。观测到的尖峰位于最早几次 load 样本，[原始峰值时序](peak-observations.json)保留了实际样本，首个 load 样本不等于精确负载起点。

下一步只提出三个可证伪的诊断，尚未实施或测量：

| 假设 | 最小诊断 | 排除条件 |
| --- | --- | --- |
| 30 个并发 native fetch 在 head 等待或 drain 期间产生较大的初始块或 native 读取队列 | 单独诊断 host 只记每个请求的首个读取时间、块长最大值/分布、同时持有的字节标量和部分写入等待；同时间轴核对实际 Bun 的 native/ArrayBuffer 计数与独立进程 footprint | 大块/同时持有量及 native 读取队列都不足以解释约 60 MB 的增量，或尖峰与这些时间段不重叠 |
| chunk/Buffer 的 async 作用域和 JSC 回收时机留下短暂 backing | 确认上面的活跃字节与回收关系后，只对一项 lexical lifetime 做隔离对照，保持读取器、实际字节、所有失败/取消/半关闭/ack 语义不变 | 尖峰发生在首次 yield 前，或作用域收紧没有改变同一 Mac 上的 backing/峰值；不能仅凭源码更短认定收益 |
| 当前低频样本把短峰和回收过程混在一起，96 MB 是未观察到同级短峰 | 使用独立低开销进程采样器验证时间分辨率，并与 scalar-only 诊断时序对齐；所有新结果单独归档 | 更密集且独立的采样仍在多轮中复现同样的低峰，才可排除这一解释；本报告不回填旧样本 |

已有 [Linux 直接写入视图实验](../../../benchmarks/2026-12-03-linux/bun-socket-views/README.md)反而提高了峰值，说明 `Buffer.from(chunk.buffer, …)` 不能直接当作应删除的全文复制。现阶段不重复把“去掉 Buffer”当作结论。任何后续候选仍需通过同一 Mac 的三轮窗口、180 条配对流、实际凭证、33 次上传和备份护栏，再判断资源收益。按当前约 36 MB 的 Python/Tk 和约 4.7 MB 的 Rust，Bun 的峰值需稳定低于约 59 MB 才有空间满足整组 100 MB。

### 计数接口与低干扰诊断方案

已阅读既有 `build/lite/bun-memory.mjs`，以及固定 Bun `744846f844374847c902b5e7fd59b4342a51ef99` 的真实实现。[文件摘要、代码片段和限制](bun-memory-api-audit.json)保留了来源。这次 Mac 产物记录了 1.4.2 和二进制 SHA，没有另存 `--revision`；未来诊断应额外记录并核对 revision。

`process.memoryUsage()` 的入口没有显式 GC 或 `mi_collect` 调用，但会分配结果对象。`heapUsed` 是最近一次 GC 的缓存读数，`external` 为 JSC `extraMemorySize + externalMemorySize`，`arrayBuffers` 只覆盖已登记 backing，不含全部 TypedArray/Buffer。三项不能相加，也不能把 `external - arrayBuffers` 命名为准确的 native-fetch 内存。`bun:jsc.heapStats()` 还会遍历/排序对象类型，可能执行 full GC，并无条件调用 `mi_collect(false)`，不适合作为不影响回收的高频探针。既有 preload 默认 500 ms 只调用轻量入口，详细 heapStats 位于显式强制 GC 分支；本方案不启用该分支。即使将来做显式 GC 因果诊断，也必须独立记录，不能进入默认 benchmark。

固定 Bun 的 `FetchTasklet` 也把按完整 Content-Length 的预留限制在 `BodyReceiveMode::BufferAll`。不能仅凭测试厂商设置了 Content-Length，就认定当前 for-await 路径为每条响应预留全文。后续可核对的 native 层是 scheduled response buffer、ByteStream 临时传递和容量保留；它们尚未在这份运行中计数，不把源码上的潜在容量当作实际常驻字节。

后续诊断先分三层，尚未新增代码、CI 或负载：

1. 由独立原生采样进程记录已归属 Bun 的 footprint、实际采样间隔及 TCP FD 队列。固定 XNU 的 `PROC_PIDLISTFDS` / `PROC_PIDFDSOCKETINFO` 提供 `soi_rcv/soi_snd`，其 `sbi_cc` 和 `sbi_mbcnt` 直接来自 socket buffer。按已知环回厂商与 Rust upload 地址区分连接，保留 FD 关闭竞态。它们是独立内核队列指标，不能加进应用 footprint，也不等于 Bun 内部 HTTP 缓冲。
2. 在单独声明的诊断 host 中，只用有限标量记录 chunk 长度、同时持有字节、head/drain 等待和轻量进程计数。预先分配小型有限记录区，负载结束后统一写出，避免每块同步 JSON/文件写入或额外读取 `.buffer` 改变物化行为。与原生采样做有读数误差范围的时钟对齐；不保存 body/view 引用，不调用 heapStats/GC。诊断开销需与未插桩运行分开记录。
3. 若峰值来自 external/native 类而公开计数仍无法细分，先依据真实 Bun fetch/ByteStream/socket 分配路径提出具体 native counter，再决定是否值得准备纯计数的独立 Bun 构建。该构建是新的、需要单独固定 SHA 和验证的运行时，不能把其数字混入当前候选。当前公开接口不足以精确分开 extraMemory、native fetch 和 socket allocation，保留这个归因限制。

已有两组 `--smol` 对照：[Rust 套接字结果](../../../benchmarks/2026-12-03-linux/rust-plugin-gateway/README.md)、[Go/Bun 结果](../../../benchmarks/2026-12-03-linux/README.md)，以及 [64 KiB 原生读取实验](../../../benchmarks/2026-12-03-linux/bun-native-read.md)，都没有支持作为既定优化。没有新的分类证据前，不重复这些参数或读取器候选，也不以单次 96 MB 或直接换 B6 作为达标方案。
