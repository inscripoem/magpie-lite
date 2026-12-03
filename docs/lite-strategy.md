# Magpie Lite 的实现战略

调研日期为 2026-12-03。当前验证基线为上游 `18ce2cf158a380e46b0d6f941343f9bf4b4901fb`。

唯一硬约束是与 Magpie 完全兼容。功能、提供商、插件、配置、历史状态、备份、同步格式以及无损双向迁移，都是该约束的组成部分。资源占用是约束内的优化目标；语言、架构和是否重写都服从这两个要求。目标平台是 macOS、Linux 和 Windows；重点负载是多个账号和插件、5–30 个并发请求。

## 决策

当前可运行基线仍是上游 Go 和 Bun 实现。开发重点转向 Rust 网关，并继续以原版 Bun 宿主承载真实插件；保留上游源码锁、原生测试和双向迁移检查，用它们验收替代组件。Rust 目前只是尚未接入正式构建的不完整工程，Go 基线仍是兼容对照。运行时变更以整树实测和行为差分决定。

现有证据优先支持 Rust 网关与原版 Bun 插件宿主之间的低开支流式路径。将网关的外部路由、插件 API 和数据行为逐一纳入差分验证，对照上游同一版本接入。语言替换进入正式构建须同时验证完整兼容、原生负载和跟进上游的成本。

正式页面优先复用上游前端，保留原版开启减弱动态效果时的布局、静态插画和基础交互动效。在打包阶段应用小范围、有源码锚点的变换，随上游一起验证。原生 Providers 名单继续用于拆分运行时成本和检查账号交互，正式界面的资源验收使用完整页面与插件界面。

约 100 MB 是 30 并发的阶段性资源目标。达到后继续探索包体、冷启动、空闲与负载开支，逐项记录兼容验证、整树净收益和延迟代价。目录索引的生成、更新及失效回退成本也进入资源账本。

后续还需有针对性地比较可选的网关、桌面和 JavaScript 运行时框架，以及它们的包体、整树开销、兼容工作量和上游跟进成本。研究服务于可交付实现，不应以独立微基准替代兼容产品或反复扩大预研范围。最新代码状态与下一步详见[开发交接](lite-handoff.md)。

## 30 并发约 100 MB 的可行性

采用门槛是现有基准中 30 并发时的整棵应用进程树接近 100 MB。各候选保持同一平台、原生场景、两个提供商插件、约 4 MiB SSE 响应、每读 16 KiB 暂停 5 ms，并校验完整响应、原生交互、插件功能和双向迁移。Windows 的私有驻留工作集与 Linux 的 PSS 各自做同平台配对，同时记录 CPU、首字节和完成延迟。

固定上游 `18ce2cf1` 以 `app providers` 启动，在同一 Windows runner 完成三轮 30 并发测试，两个插件实际参与请求。峰值居中的一轮共 427,978,752 字节，也就是 408.15 MiB。以下占用来自同一个组峰值样本。[原始测量](checks/2026-12-03/windows-footprint/app-47020156700-paired.json)

| 组件 | 私有驻留工作集 |
| --- | ---: |
| Magpie 主进程 | 96.92 MiB |
| Bun 插件宿主 | 155.89 MiB |
| WebView2 | 154.50 MiB |
| 其他子进程 | 0.84 MiB |

这个样本需要减少 76.6% 才能达到 100,000,000 字节。按同一样本扣除主进程的全部开支，剩余进程合计 311.23 MiB。Go 软上限、Bun 读取适配和 Rust 分片解码的配对结果也没有显示接近这个量级的整树收益。[Go 软上限](benchmarks/2026-12-03-linux/gateway-observers/README.md) · [Bun 读取](benchmarks/2026-12-03-linux/bun-native-read.md) · [Rust 解码](benchmarks/2026-12-03-linux/host-codec.md)

Linux 的独立试验让新配置的托盘按需创建两个窗口。零 WebKit 渲染进程时，30 并发的整树 PSS 峰值仍为 437.53 MiB，对照为 675.34 MiB。这个配对量化了推迟一个未使用窗口的收益。[Linux 原生试验](checks/2026-12-03/linux-tray-first-47028193124.json)

达到采用门槛需要同时显著降低界面、插件执行和网关开支。保留 OpenCode、Pi、插件页面沙箱及同步格式是替代设计的前提。完整功能、正式页面与三平台同负载的整体验收仍待完成。[插件运行时契约](subsystems/plugin-runtime.md)

## 二进制传输与原生控件的候选架构

真实 Bun 插件仍发起供应商请求，宿主将原版响应头发给 Go，正文使用私有二进制通路。保留原迭代器的版本解决了直接原生上传留下的锁定差异，并覆盖了克隆与重包时的原路径、超过 100 MiB 的响应、回压、取消和截断。它在 Linux 无窗 30 并发配对的峰值 PSS 约为 409 → 305 MiB。[原型及行为数据](benchmarks/2026-12-03-linux/plugin-body-transport/README.md)

原生 Providers 名单已接入真实 Magpie API。三组可见窗口配对合计验证 180 条负载流及 12 条预热流，组合的 Go、Bun 和前端进程树峰值约 396 → 297 MiB。这个阶段覆盖可用的名单与合成账号切换。原编辑器和原插件页在打开时的资源、三平台发布和完整兼容仍有独立验收要求。[组合数据](benchmarks/2026-12-03-linux/plugin-body-transport/native-roster-paired.json)

同一个原版 API 上，Tcl/Tk 和进程内 C 请求绑定显示相同的 1000×630 名单并完成原账号切换。独立会话读回新账号，两种 UI 空闲 PSS 为 27.33 → 15.97 MiB。该数据单独采集，下一阶段用真实 Rust 插件状态接入同一名单并合测。[原生窗口和复现](../build/lite/experiments/native-provider-roster/README.md)

网关的活堆样本约 19 MiB，30 并发运行累计分配约 4.49 GiB。进一步压缩 Go 开支需要减少 SSE 响应链上的重复临时分配，并实测既有网关逻辑与后台启动职责的驻留成本。48 MiB 软上限在同一新通路上节约约 48 MiB 峰值 PSS，CPU 却从 13.00 增至 35.93 秒。独立的双源转发探针给出 Go 4.13 MiB 与 Rust 1.59 MiB 的转发进程峰值预算，完整网关和插件运行时另有成本。[堆剖析](benchmarks/2026-12-03-linux/plugin-body-transport/stock-30.heap.pb.gz) · [软上限数据](benchmarks/2026-12-03-linux/plugin-body-transport/go-memory-limit.json) · [独立转发对照](benchmarks/2026-12-03-linux/plugin-body-transport/relay-budget.json)

保持真实网关和迭代器传输，逐级精简 Go 启动后，无原生窗口的三轮峰值中位数为 309.38、287.55、268.03 MiB。最薄入口省略了部分正式启动职责，峰值时的 Bun 仍占 105–137 MiB。保留正式 `serve` 的 SSE 缓冲复用在另一组配对中把峰值从 290.38 降至 269.09 MiB，同时首字节 P95 上升。继续比较直接写入内部连接的 Bun 宿主和 Rust 启动这一宿主的开支，两路都沿用现有负载。[精简入口对照](benchmarks/2026-12-03-linux/plugin-body-transport/README.md#网关入口与驻留页) · [SSE 缓冲复用](benchmarks/2026-12-03-linux/plugin-body-transport/README.md#sse-缓冲复用)

Rust 窄网关直接启动 Bun 宿主，首版用原宿主帧在三轮 30 并发测得整树峰值中位数 160.27 MiB，同组 Go `serve` 为 448.96 MiB。随后对齐账号选择并修正套接字截断，同一 Rust 二进制在新一组的峰值从 151.73 降至 100.79 MiB。中位峰值时 Rust 约 3 MiB，主要开支集中在 Bun。低开支流式路径是当前架构原型。正式采用还需接回原生界面，并用原版做路由、全插件与双向数据的完整对照。[Rust 与真实插件的实测](benchmarks/2026-12-03-linux/rust-plugin-gateway/README.md)

Rust 已与可见的原生 Providers 名单合测。保持同一网关、Bun 和负载，以按需读取的目录替代全量解析后，三对 30 并发整树峰值中位数为 121.08 → 96.73 MiB，候选三轮的最高值为 111.56 MiB。真实窗口切换账号后，下一个请求按所选账号到达供应商夹具。正式实现需要将完整兼容和三平台同负载纳入验收。[短跨度最终配对](benchmarks/2026-12-03-linux/rust-native-roster/README.md)

连接上游 B6 的已安装插件后，同一个 Rust 二进制严格保留原版 Go 公开账号 ID、pin、完整模型字段与显式刷新。Linux 单个已安装插件、两个账号的三对无窗 30 并发，目录按需读取将峰值 PSS 中位数从 108.29 降至 84.73 MB，最高 91.53 MB，首字节 P95 增加约 217 ms。索引在采样前生成，完整前端与全部兼容路径另需合测。[原版账号 ID 与插件行为](benchmarks/2026-12-03-linux/rust-installed-provider/README.md) · [目录索引的配对记录](benchmarks/2026-12-03-linux/rust-installed-provider/indexed/README.md)

## Boa 插件宿主候选

Boa 可以作为 Rust 内嵌 JavaScript 引擎的实验候选。已核对其 `2d8a534c683d386144d202e88e642c7e09382e01` 源码。当前示例运行时提供部分 Web API 和 `process` 能力；现成 `BlockingReqwestFetcher` 在返回前读取完整正文，`JsResponse` 使用 `Rc<Vec<u8>>` 保存正文，不能直接承接 Magpie 的 SSE、取消和回压。它也提供异步 Fetcher 扩展点，完整流式宿主可以另行实现。[源码核对及门槛](checks/2026-12-03/boa-runtime-audit.json)

现有 Magpie 宿主直接依赖 Node 的文件、加密、HTTP/2、TLS、流和异步上下文 API，以及 Bun 的 shell、子进程、代理与包解析行为。真实 Pi 依赖还包含 TypeScript 加载和 Worker/WASM 路径，安装包仍由 `bun add --ignore-scripts` 执行。使用 Boa 需要补齐这些实际宿主契约，再比较完整运行时的包体、安装字节和同一 30 并发负载。当前没有 Boa 兼容宿主或资源实测，默认运行时维持现有兼容实现；保留两个同时工作的运行时也需要核算叠加开支。

## 参考项目与可借鉴范围

| 项目 | 已核实的做法 | 对 Lite 的启发与边界 |
| --- | --- | --- |
| [CCS 维护的 CLIProxyAPIPlus](https://github.com/kaitranntt/CLIProxyAPIPlus/blob/main/README-ccs-fork.md) | 同类多提供商代理的维护分支；每日合并主线，针对确定的提交运行构建与测试；冲突单独报告 | 快速变化的认证与协议逻辑适合尽量共享。自动合并干净，不代表行为已经兼容；不能照搬其忽略特定目录冲突的策略 |
| [CLIProxyAPI Pro](https://github.com/KSAMNI/CLIProxyAPI-PLUS/blob/main/README_EN.md) | 以可重复补丁、overlay 和构建工作流维护定制层，而非复制维护两套完整源码 | 发行版也可以有独立的产品目标，不必重写全部核心；其新增接口和数据格式不是 Magpie 兼容性的证明 |
| [VSCodium](https://github.com/VSCodium/vscodium) | 自动获取并构建 VS Code 源码，按上游发布更新 | 可借鉴构建派生和小差异维护；[其文档](https://github.com/VSCodium/vscodium/blob/master/docs/extensions.md)也说明，品牌、市场和部分扩展限制会影响兼容，源码相同不是充分条件。它也不是显著降低内存的案例 |
| [Valkey 8 的内存优化](https://valkey.io/blog/valkey-memory-efficiency-8-0/) | 通过字典和 key 的布局改进降低内存；官方特定数据集的总内存降幅约 20.6% | fork 仍可以深入优化运行时。数字依赖其负载，不能外推到 Magpie；该案例也不能证明长期追踪 Redis 最新版的成本低 |
| [Turso 的 SQLite 兼容表](https://github.com/tursodatabase/turso/blob/main/COMPAT.md) | Rust 重写，跟踪明确的 SQLite 版本，使用差分测试；文件格式支持与 SQL/C API 的完成度分开记录 | 可借鉴锁定基线、差分测试和往返迁移；其兼容表仍有部分支持的项目，不能拿它证明完整重写能立即完全兼容 |
| [Theia 的扩展兼容文档](https://theia-ide.org/docs/user_install_vscode_extensions/) | 跟踪明确的 VS Code API 版本，公开尚未实现或仅提供 stub 的 API | 插件能安装、能加载，不等于全部语义兼容。Lite 的硬约束不接受以 stub 冒充兼容 |

[Bifrost 的 Go 核心](https://github.com/maximhq/bifrost/blob/main/core/go.mod)和 [TensorZero 的 Rust 网关](https://www.tensorzero.com/docs/gateway/benchmarks)说明两种语言都可用于高性能 LLM 网关。各项目自己的基准使用不同环境、版本和功能配置，不能直接比较语言，也没有证明它们能兼容 Magpie 的提供商、插件或数据。它们是实现和测试方法的参考，不是直接替换 Magpie 的候选后端。

## Magpie 的实际兼容边界

当前源码中至少有三种插件运行路径：

- `plugins/` 和 `internal/pluginrt`：编译到 Go 程序中的内置插件、注册和生命周期。
- `internal/plugin/host.js`、`pi.js` 和 Go 侧宿主：外部 OpenCode/Pi 插件、认证、模型、fetch、流控、事件和取消。
- `internal/middleware`、`internal/agentplug`、`internal/jsmod`：进程内的 JavaScript 执行和桥接。

所以保留原版 Bun host.js 只是必要组成部分，不能单独兑现整个插件生态兼容。代理后面常驻完整 Go Magpie 的 Rust 外壳也不会自动减少总开销。

`internal/backup`、`internal/davsync`、`internal/provider`、`internal/settings` 等持久化与同步实现先保持上游原样。不能通过改名 JSON 字段、改变默认值、缩小语义范围或写入原版不理解的必需状态换取资源收益。未来任何替换都必须通过原版读取 Lite 输出、Lite 读取原版输出的测试，包括出错、冲突、账号刷新和旧数据场景。

完全兼容必须指向一个可复现的上游版本。新上游版本到来时要检测、移植、验证，再提升所声明的兼容基线；不能声称尚未测试的最新提交已兼容。这是验收对象的版本标识，不是允许按需放弃功能。

## 已有实验与证据的边界

- 源码检查将 2,921 个运行时、数据及资源文件与锁定上游对照。三平台的打包回归涵盖加密备份双向读写、本地 S3、浏览器功能和原生构建。AppKit、WebView2 和 Linux 的实际窗口有独立测试。[打包回归](checks/2026-12-03/default-runtime-47024700761.json) · [原生窗口](checks/2026-12-03/native-platform-47024734246.json)
- 新旧 v1 完整备份、当前 v2 部分备份和 WebDAV、S3、GitHub 本地交换均有二进制验证。旧版以完整 v1 备份走回退路径。所有真实供应商账号与未经测试的第三方插件仍需覆盖。[迁移验证](checks/2026-12-03/library-migration-47018137404.json)
- 当前网关用 Go，外部插件沿用 Bun。Rust 宿主分片解码试验在 30 并发时把采样 CPU 从 17.76 降到 15.54 秒，进程树峰值 PSS 从 413.77 增到 423.59 MiB。[Go 与 Rust 对照](benchmarks/2026-12-03-linux/host-codec.md)
- Linux 纯托盘默认构建使用两个插件、30 并发时，进程树峰值 PSS 约 785 → 676 MiB。Windows 单独验证托盘按需主窗时，进程树峰值私有工作集约 356 → 322 MiB。macOS 的原生候选数据只覆盖能够归属的进程，30 并发峰值尚无下降证据。[Linux](benchmarks/2026-12-03-linux/README.md) · [Windows](checks/2026-12-03/windows-main-startup-47022165123.json) · [macOS](checks/2026-12-03/macos-footprint/README.md)
- 对启用正文导出的大请求，网关释放副本上的完整正文引用。Linux 30 并发在完成后的整树 PSS 为 289 → 216 MiB，预览、脱敏和全文归档通过回归。[大请求对照](benchmarks/2026-12-03-linux/observer-retention/README.md)

## 接下来的验收与替换顺序

1. 建立原版与 Lite 的完整进程树基线：网关、桌面 WebView、Bun、插件子进程；记录 RSS/PSS 或平台对应指标、CPU、启动、包大小、TTFT、P95/P99。使用同一份合成账号、同一组插件、同负载，含 5/30 并发、慢消费者和取消。
2. 验证数据契约及插件行为。保留上游测试，增加跨二进制往返和差分检查；macOS、Windows 的原生行为需要在对应系统执行。
3. 按 profile 的贡献排序优化内部结构。打包资源与内存、CPU 分别计量，不将功能关闭、减少并发或提高延迟隐藏为无代价的优化。
4. 围绕 Rust 产品实现选择需要替换的组件；只对关键架构决策进行同负载的框架比较。只有整个进程树净收益成立、尾延迟可接受且兼容验证通过，才启用替换。
5. 上游更新先产生变更报告，逐个处理契约变化，再运行兼容与资源回归测试。持续关注本地差异规模以及每次更新的实际维护成本。

所有性能目标都是在完全兼容前提下尽量优化的方向，不为项目新增第二条未经用户确认的硬约束。
