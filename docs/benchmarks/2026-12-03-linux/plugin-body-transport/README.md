# 插件响应的二进制传输

在 Linux amd64、Go 1.26.8、Bun 1.4.2 运行实际 Magpie CLI。每组配对使用同一个二进制和同一批临时配置。两个提供商插件均执行原账号加载和 `options.fetch` 调用。两档并发各跑三对，每条输出约 4 MiB SSE，客户端每读 16 KiB 暂停 5 ms。两个传输试验分别有 210 条负载响应通过哈希、事件和结束标志校验。[复现脚本](../../../../build/lite/experiments/plugin-body-transport/README.md)

| 同一二进制的 30 并发配对 | 峰值 PSS | 采样 CPU | 请求总耗时 P95 |
| --- | ---: | ---: | ---: |
| 原宿主 → 直接原生上传 | 433.83 → 247.57 MiB | 15.15 → 14.13 秒 | 5.44 → 4.67 秒 |
| 原宿主 → 保留迭代器的上传 | 409.04 → 305.31 MiB | 15.14 → 13.36 秒 | 4.66 → 4.30 秒 |
| 最后版迭代器默认 → `GOMEMLIMIT=48MiB` | 300.88 → 253.19 MiB | 13.00 → 35.93 秒 | 4.33 → 11.86 秒 |

峰值 PSS 先按采样时刻汇总进程树，再按同组的三轮取中位数。CPU 为各轮已采样的进程 CPU 差值。P95 取该组所有请求的最近秩。各行内部有相同的可执行文件和负载。源码试验的演进使组间的可执行文件摘要不同。[直接上传逐轮数据](native-pilot.json) · [迭代器上传逐轮数据](iterator-pilot.json) · [Go 软上限逐轮数据](go-memory-limit.json)

直接原生上传会使已读完的原始 Bun `Response.body` 保持锁定，插件晚些调用 `getReader()` 时出现差异。迭代器上传使用另一个流承载二进制连接，真实插件保存原响应的三个样本均和对照一样已消费、已解锁且可取 reader。克隆和重新包装的响应均准确回到原宿主协议，另一个正常插件继续上传。[响应引用和回退检查](body-parity.json)

最后版在实际网关上通过了慢读时供应商确实暂停、客户端断开停止上游、104,860,408 字节完整 SSE、供应商截断和其后请求恢复。两条完整流的正文摘要与对照相同。截断回复保留原版的三个完整事件、错误文本和结束形态。[网关行为原始数据](gateway-parity.json)

试验启动开关限合成环回提供商。同一份 CLI 传输试验已在 Linux、macOS、Windows 上通过背压、取消、长流、截断和恢复检查。生产传输还需验证实际供应商 TLS、代理、压缩、原生安装及完整插件生态。[三平台运行](https://github.com/inscripoem/magpie-lite/actions/runs/47034324550) · [逐架构产物核验](../../../checks/2026-12-03/plugin-body-contract-47034324550.json) · [战略与原生基线](../../../lite-strategy.md)

## 与原生 Providers 列表合测

Linux 上保留可见的 Tk Providers 列表，账号和模型来自同一实际 Magpie 后端。测试还从原生控件切换合成账号，再用独立会话确认原 API 的结果，并验证原编辑器地址。两版各跑三次 30 并发，验过 180 条负载流与 12 条预热流。Go、Bun 和 Tk 的负载峰值 PSS 中位数从 396.43 降到 297.11 MiB。Tk 负载阶段约占 27.34 MiB。采样顺序读取两个进程树并去重，峰值读取跨度最长 583 ms，私有显示服务和模拟供应商不计入应用数据。原编辑器和插件 WebView 开着时的负载仍需单独验证。[组合逐轮记录](native-roster-paired.json)

## Go 网关的下一处开支

最新迭代器模式的另一个 30 并发样本在整个采样结束后获取 Go 堆剖析。GC 后活堆为 18.95 MiB。采样估算本轮累计分配约 4.49 GiB，集中在 SSE 响应链上的错误判定、文本检查、成员名称改写和使用量观察器。[Go 堆原始剖析](stock-30.heap.pb.gz)

## 网关入口与驻留页

相同的迭代器传输、真实网关路由、两个 Bun 夹具插件与 30 并发负载下，三个入口各运行三轮，共验证 270 条负载流和 18 条预热流。以下是各轮峰值与 CPU 的中位数。总耗时 P95 先按各轮计算，再取中位数。[入口源码与复现](../../../../build/lite/experiments/gateway-entrypoint/README.md) · [首轮](gateway-entrypoint/first.json) · [后续两轮](gateway-entrypoint/rotated.json) · [构建参数](gateway-entrypoint/build-provenance.txt) · [源码摘要](gateway-entrypoint/source-hashes.json)

| 入口 | 空闲 PSS | 峰值 PSS | 采样 CPU | 总耗时 P95 |
| --- | ---: | ---: | ---: | ---: |
| 原 `serve` | 160.34 MiB | 309.38 MiB | 12.80 秒 | 4.17 秒 |
| 直接启动原监听器 | 146.34 MiB | 287.55 MiB | 14.32 秒 | 4.59 秒 |
| 在夹具监听器使用原 `Front()` | 141.49 MiB | 268.03 MiB | 13.88 秒 | 4.27 秒 |

最薄入口的三次整树峰值里，Bun 当时分别占 137.14、105.17 和 114.61 MiB。该入口省略正常启动和后台职责，供拆分开支时参考。

另一次原 `serve` 的峰值样本中，Go 占 190.65 MiB，其中 PSS 分类为匿名页 128.18 MiB、共享内存页 62.47 MiB。Bun 占 123.58 MiB，其中匿名页 91.75 MiB、文件页 31.84 MiB。Go 可执行文件位于 tmpfs，记录保留了内核分类，具体映射的归属需看 `smaps`。[同一峰值样本的页分类](pss-attribution.json)

## SSE 缓冲复用

两种网关都使用 `serve` 和同一迭代器传输，两档并发各三组交替配对。每轮使用新进程，响应大小、慢读、账号和插件相同。210 条负载流和 24 条预热流的内容及结束事件全部验证。候选让同步过滤器借用完整的 SSE 行，复用写入和扫描缓冲，保留部分行的所有权。32 KiB 及以上的事件继续使用原 JSON 解码。分配数据为同轮负载结束后的 Go profile 估算值。[逐轮数据](sse-buffers/paired.json) · [复现](../../../../build/lite/experiments/plugin-body-transport/README.md#sse-缓冲复用)

| 并发 | 峰值整树 PSS | 采样 CPU | 首字节 P95 | 完成 P95 |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 212.19 → 189.41 MiB | 2.22 → 1.36 秒 | 71 → 60 ms | 1,650 → 1,536 ms |
| 30 | 290.38 → 269.09 MiB | 14.69 → 11.19 秒 | 1,572 → 2,061 ms | 4,899 → 4,407 ms |

30 并发的每一对都降低了整树峰值。Go 自身峰值中位数从 185.25 降至 148.50 MiB，同组 Bun 自身峰值从 124.25 升至 130.75 MiB，两种进程可能在不同时刻达到各自峰值。30 并发的累计 Go 分配从约 4.50 GiB 降至 454.92 MiB，主要差额来自防循环、错误判定、成员命名和行复制。GC 后活堆为 18.97 → 19.22 MiB。首字节 P95 在三轮分别从 1,500、1,625、1,542 ms 变为 2,015、2,306、1,699 ms。候选保留为独立试验。[分配账目](sse-buffers/allocation-ledger.json) · [第二轮原始堆剖析](sse-buffers/heaps/paired-2-30-baseline.pb.gz) · [同轮候选剖析](sse-buffers/heaps/paired-2-30-candidate.pb.gz)

候选通过 48 个定向顶层测试和 920 个子项，包括 JSON/SSE 慢读、40 MiB 长流和阻塞客户端隔离。真实 CLI 另通过 104,860,408 字节长流、取消、回压、截断和恢复的行为对照。整树数字仍限 Linux 无窗夹具。正式候选还需通过竞态、完整兼容和原生场景测量。[定向测试](sse-buffers/ordinary-tests.json) · [长流行为](sse-buffers/gateway-parity.json)

迭代器模式下实际运行两个插件的四组响应，两侧的展示模型、SSE 文字与换行、用量及晚发错误都一致。成功响应从 91 输入扣除 17 个缓存读取，记为 74 个普通输入、13 个输出和 5 个推理 token。晚发错误在客户端已读到首字节后发送，两个网关都记录同样的错误文本和 `server_error`。[逐项结果](sse-buffers/accounting-iterator.json) · [核验脚本](../../../../build/lite/experiments/plugin-body-transport/compare_accounting.py)

## 直接写入内部套接字

同一 Go 二进制使用原响应的异步迭代器，候选直接将分片写入环回连接。三组 30 并发配对中，整树峰值从 316.54 降到 277.10 MiB，CPU 中位数从 13.48 变为 14.02 秒。首字节 P95 从 1,671 变为 1,911 ms，完成 P95 从 4,819 降至 4,410 ms。180 条负载流及 12 条预热流校验通过。插件持有的原始 `Response.body` 对象保持同一，完成后已消费、已解锁并可重新取得 reader。[逐轮数据](socket/paired-30.json) · [保留引用检查](socket/retained.json) · [构建复现](../../../../build/lite/experiments/plugin-socket-transport/README.md)

原长流夹具验证了 104,860,408 字节、背压、取消、三条完整截断事件及恢复。首版在源抛错时调用 Bun 的 `terminate()`，TCP reset 可丢失发送队列中的完整块。加入写半关闭后，3 次固定输入的慢读探针各保留了全部 393,312 字节，等待接收确认期间也可取消。修正版的实际 Go 网关在 Linux、macOS、Windows 上都通过了与原分帧协议的长流和截断对照。[原长流对照](socket/gateway-parity.json) · [慢读 TCP 差分](socket/half-close-probe.json) · [修正后三平台产物核验](../../../checks/2026-12-03/plugin-socket-contract-47037246983.json)

更强的网关背压诊断中，首轮原宿主帧和修正版都交付 960 个完整事件，摘要、来源错误和结束事件一致，首版套接字交付 60 个事件。复跑时第一个和第三个数字分别为 914 和 942，Bun 读取截断源的时序影响了实际产出的事件数。固定输入的 TCP 探针和标准长流夹具作为修正的可重复验证。[首轮原始数据](socket/half-close-queued-first.json) · [复跑原始数据](socket/half-close-queued-repeat.json)
