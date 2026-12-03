# Magpie Lite 的实现战略

调研日期：2026-12-03。当前验证基线：上游 `f2bc054267f7e2ea024f1b327b09e99059d20f5c`。

唯一硬约束是与 Magpie 完全兼容。功能、提供商、插件、配置、历史状态、备份、同步格式以及无损双向迁移，都是该约束的组成部分。资源占用是约束内的优化目标；语言、架构和是否重写都服从这两个要求。目标平台是 macOS、Linux 和 Windows；重点负载是多个账号和插件、5–30 个并发请求。

## 决策

以追踪上游的低资源发行版为起点，维持可审查的小范围运行时改动。可以用 Git fork 保存源码，也可以将成熟的改动整理为固定版本上的补丁和构建脚本。两种仓库形式都不能代替性能工作；不会为了保持源码相似而禁止内部重构或局部重写。

当前不做从零开始的 Rust 全量重写。先测量整个进程树，在兼容测试的保护下改进缓冲、数据结构、缓存、后台工作、资源生命周期和依赖链接。只有在测量显示某个边界值得替换、Go 方案效果不足、Rust 原型通过同一组兼容验证且有实际收益时，才替换该组件。

这不是“只换界面”。若最终主要收益来自原有运行时的结构优化，而不需要更换语言，同样满足产品目标。也不能将首次减少几 MiB 的实验叫作已经实现了 super lightweight。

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

以下是本机 Linux/amd64、Go 1.26.8 的开发实验，不是三平台验收结果：

- 源码检查将 2,912 个运行时、数据及资源文件与锁定上游对照。已审查差异涵盖插件回复去除重复文本和 Linux 主窗口按需创建。Go 测试、浏览器测试和 fixture 另行运行，构建时的装饰资源变换有打包后验证。
- 释放插件回复解码后冗余的 Base64 文本，不改变协议、流控额度或并发数。相同组件基准的 30 个积压调用，存活 Go 堆由约 32.9 MiB 降到 14.9 MiB。它不是整个程序内存下降 55% 的证据，也不能推出 CPU 或延迟改善。
- 装饰性脱敏演示视频、海报可以在打包时省去，演示脚本改为保留详情页所需变量的空实现，同时保留其 DOM 锚点。保留实际脱敏功能；已有打包后的浏览器回归测试。初步减少约 3.2 MiB 的发布内容，远不足以单独满足全运行时轻量化目标。
- 两个真实二进制已运行合成数据的备份往返：原版 → Lite → 原版，以及 Lite → 原版 → Lite。覆盖设置、提供商模型/headers/多 key、插件选项和插件 OAuth 凭据。它不是所有历史版本、全部同步后端或所有真实账号的验证。
- 全量测试和 race 检查的结果必须在运行结束后单独记录。未完成、未执行和未通过均不能写成通过。

当前 Lite 在 Linux 仅托盘、双插件、30 并发的完整进程树对照中，峰值 PSS 约 785 → 676 MiB。无原生窗口时的显著运行时收益仍待建立。Bun `--smol` 等实验与适用范围见 [Linux 开发报告](benchmarks/2026-12-03-linux/README.md)。

## 接下来的验收与替换顺序

1. 建立原版与 Lite 的完整进程树基线：网关、桌面 WebView、Bun、插件子进程；记录 RSS/PSS 或平台对应指标、CPU、启动、包大小、TTFT、P95/P99。使用同一份合成账号、同一组插件、同负载，含 5/30 并发、慢消费者和取消。
2. 验证数据契约及插件行为。保留上游测试，增加跨二进制往返和差分检查；macOS、Windows 的原生行为需要在对应系统执行。
3. 按 profile 的贡献排序优化内部结构。打包资源与内存、CPU 分别计量，不将功能关闭、减少并发或提高延迟隐藏为无代价的优化。
4. 为值得替换的组件定义窄接口，先做 Go 优化与 Rust 原型的同负载比较。只有整个进程树净收益成立、尾延迟可接受且兼容验证通过，才启用替换。
5. 上游更新先产生变更报告，逐个处理契约变化，再运行兼容与资源回归测试。持续关注本地差异规模以及每次更新的实际维护成本。

所有性能目标都是在完全兼容前提下尽量优化的方向，不为项目新增第二条未经用户确认的硬约束。
