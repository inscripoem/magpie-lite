# Magpie Lite 开发交接

交接日期：2026-12-03。用户要求暂时停止当前开发，由另一位 Agent 继续。本文件记录目标、已交付状态、证据边界和下一步；更详细的历史决定见[实现战略](lite-strategy.md)，仓库规则见 [AGENTS.md](../AGENTS.md)。

## 用户最初的目标与约束

做一个真正轻量、响应快的 Magpie Lite，优化**整个程序**的包体和运行时资源，而不仅是简化页面。用户认为原版有偏重的动画和部分指南、拟人素材，希望压缩不必要的资源和运行开销。

**唯一硬约束是与 Magpie 完全兼容。** 这包含全部核心功能、提供商和插件体系，以及已有配置、账号、历史、备份和同步格式；用户应能从 Magpie 无损迁移到 Lite，也能迁回。要能便捷跟进 Magpie 的快速更新。兼容性以可复现的特定上游版本为验收对象；不能以加载少数插件或关闭功能代替完整兼容。

目标平台为 macOS、Linux 和 Windows。用户的典型负载是多个账号和插件、5–30 个并发请求；重点希望在现有 30 并发基准下，将**完整应用进程树**的内存压到约 100 MB。它是重要的阶段目标，不是已经实现的结果；统计方法和是否含界面必须明确。达到后也要继续优化包体、空闲与负载内存、CPU、启动和延迟，不能为数字破坏兼容。

页面仍需美观，保留最基础的动画，体验至少接近原版开启「减弱动态效果」的程度。可以复用并优化原版前端；压缩、按需加载或调整指南与插画时，也必须核对功能和插件页面兼容性。

用户近期明确要求聚焦 Rust 方向、直接推进最终产品，避免无止境预研；同时要求下一阶段研究和测试不同框架，在包体、运行资源、上游兼容性与跟进成本之间寻找最佳平衡。应做有决策价值的对照，并将结果落到可用实现，不要把更多原型报告当成产品完成。

## 当前实际状态

- 当前可运行产品仍是追踪上游的 **Go 网关 + Bun 外部插件宿主**。已固定的兼容上游提交为 `18ce2cf158a380e46b0d6f941343f9bf4b4901fb`；`python3 -B build/lite/compat.py check` 最近通过，覆盖 2,921 个运行时、数据与资源文件，允许 6 项已审查差异。这是源码守卫，并非完整行为兼容证明。
- [rust/gateway](../rust/gateway/) 是新建、尚未接入发布构建或默认运行路径的 Rust 工程。它没有可用的完整应用入口、桌面产品或完整网关，不能替代现有产品，也没有证明全插件、双向迁移或三平台完全兼容。
- Rust 工程包含：原版配置和插件路径的只读解析 `config.rs`；Bun 宿主 RPC、流控及取消 `plugin_host.rs`；异步 HTTP 与插件流桥接 `server.rs`、`plugin_http.rs`；部分提供商列表保留规则 `providers.rs`；原版 `usage.jsonl` 的部分读写 `usage.rs`。这些是组件，尚不是完整业务链路。`Cargo.toml` 已列出跨平台进程树代码预期使用的直接依赖，但进程树实现尚未落盘或接入。
- 被中断的并行任务原计划继续实现宿主初始化、插件提供商/账号目录、访问控制及跨平台进程树；交接时这些新模块尚未落盘，不能当成已完成。原版登录恢复、代理、宿主重启、通知业务处理和退出清理等都需继续实现和验证。
- 原版的插件生态不止外部 Bun 宿主，还包括内置插件与生命周期、OpenCode/Pi 插件、网关中间件和其他 JS 桥接。必须参考 [子系统文档索引](subsystems/README.md) 及对应源码覆盖这些路径。

## 已有验证与数字的边界

Rust 工程组装时的 Linux 全量常规测试曾有 **45 项通过、2 项按设计忽略**。之后新增的真实 HTTP → Rust → 原版 Bun host → 原版 FakeCo 插件 → 本地供应商流式测试单独通过，覆盖首段先于响应结束到达和响应头前断连取消；真实 Bun 双插件 RPC、流控、取消和认证通知测试也单独通过。后续又调整了目标平台依赖，**交接前没有重跑最终整套测试**。配置的 macOS/Windows 路径规则仅在 Linux 上模拟测试，尚未完成两平台原生验证。

用量文件模块先前在隔离测试中通过真实 Go 的双向读写、并发、替换和未完成尾行验证；它尚未接入请求处理，也不包含完整用量 API、计价、原生会话去重和所有同步语义。见 [usage_README.md](../rust/gateway/tests/usage_README.md)。

一组 Linux **无界面**五次配对试验，使用两个上游测试插件、四个合成账号、30 条各约 4 MiB 的流：Go 路径整树 PSS 采样峰中位数约 **445.375 MB**，Rust 实验路径约 **109.099 MB**，其最高采样峰分别约 **453.379 MB** 和 **115.362 MB**。完整采样汇总见 [report.json](benchmarks/2026-12-03-linux/rust-two-plugins-headless/report.json)、[verified.json](benchmarks/2026-12-03-linux/rust-two-plugins-headless/verified.json) 和[试验说明](../build/lite/experiments/rust-multiple-installed-load/README.md)。

这些数字不能当作产品已经达到 100 MB：它们测的是较早 B6 上游的 Go 和 Rust 实验二进制，不是上面的新 Rust 工程；Rust 原型没有 Go 本地请求/用量持久化；两边网关实现和传输方式同时改变，差值不能只归因于语言；没有 GUI，且负载采样最大间隔分别约 445 ms 和 1,530 ms，可能漏掉短时峰值。完整原始逐轮采样和流校验目前在本工作区 `/workspace/scratch/lite-multiple-installed-load/formal-five-pairs-serve-v4/`，该路径不保证在别的环境仍存在。仓库保留汇总、验证结果和试验脚本；跨环境复核如需逐轮原始数据应先保存或重新运行。

Boa 目前只是独立实验：发布版 Boa 0.21.0 不能直接加载原版宿主的 `node:async_hooks`，官方示例 Web API 缺少实测所需的 `ReadableStream` / `body.getReader` / `clone` 等能力。其单组件体积与空闲内存更小，不代表补齐 Node/Bun、流式、代理和插件能力后的完整程序更小。默认 JS 运行时仍是 Bun。证据和限制见 [Boa 实验](../build/lite/experiments/boa-host-probe/README.md)。

已存在的可选 Linux CLI 下载归档把当次原始 CLI 文件 94,015,650 字节压成 39,601,395 字节；这只改变可选下载格式，不证明运行内存下降，也不能外推到全部平台的安装包。

## 接手后的优先工作

1. **先恢复事实基线。** 阅读本文件、[实现战略](lite-strategy.md)、[构建与上游维护](lite-development.md)和相关子系统文档；核对 `git status`、固定上游及新 Rust 代码，保留已有实验和未跟踪文件。重新执行下方测试，确认中断后的最终状态。不要以不完整 Rust 工程覆盖现有默认产品。
2. **做出真正可运行的 Rust 网关。** 接入原版配置、真实 Bun 宿主启动和插件发现；处理宿主生命周期、进程树、代理、通知、认证变更、重启和退出。接通 HTTP 请求、完整流、背压、取消以及账号/模型选择，并将用量持久化接入真实请求。权限、跨账号隔离和认证错误行为必须与上游一致；不可用尚未实现的逻辑冒充兼容。
3. **逐项补全上游功能和迁移。** 对照固定上游的外部 API、路由/故障转移、协议转换、提供商与全部插件路径、登录/刷新、代理、后台任务、桌面接口、数据/备份/加密同步、错误及冲突行为。用真实上游测试和跨进程差分覆盖正常与失败路径；验证 Magpie → Lite → Magpie 的往返，包括旧数据和未知字段。关注已有 [续期拒绝差异](checks/2026-12-03/rust-loader-cache-refusal/README.md)等已知遗漏。
4. **复用并优化完整界面。** 原版界面和插件页面先保持功能、外观和基础动效，再针对非必要资源、加载时机及动画开销优化。原生三平台分别检查窗口、托盘、插件页面、可访问性和减弱动态效果。
5. **建立可持续的上游同步。** 保持明确的版本锁和可审查差异，自动发现上游协议/文件/测试变更，在每次升级运行行为差分、插件、迁移和资源回归；记录真正的移植和冲突成本。Rust 重写尤其要避免复制逻辑后无法及时追踪上游；是否共享或生成代码应以实际兼容和维护开销决定。
6. **在完整行为下优化并验收。** 同平台、同上游版本、同账号/插件/负载配对测量原版与 Lite，覆盖启动、空闲、5/30 并发、慢消费者、长流、取消和负载后恢复；测整个进程树及完整可见 UI。记录包下载大小、安装后大小及依赖、PSS/RSS 或平台相应口径、CPU、启动、首字节和 P95/P99。确认采样覆盖和短命子进程，说明共享页面口径；不得用关闭功能、缩短流、减少账号或遗漏进程制造收益。

## 框架与运行时研究任务

研究要围绕实际瓶颈和具体交付决策，先定义兼容测试，再做小而可复用的同条件比较。保留 Rust 产品推进方向，但允许证据推翻具体技术选择；完整兼容优先于任何语言或框架偏好。

| 范围 | 候选与需要回答的问题 |
| --- | --- |
| 网关与异步运行时 | 当前使用 Rust、Tokio 和 Hyper；按需比较其他 Rust HTTP/异步栈及更少依赖的组合。测完整路由与流式工作负载的内存、CPU、尾延迟、启动和包体，评估跨平台、可靠性和移植上游逻辑的成本。 |
| JS 与插件宿主 | 以原版 Bun 为兼容基线，评估 Boa、QuickJS、V8/Deno 或其他可行实现。真实插件必须覆盖 Node/Bun API、ESM/TypeScript/包安装、Pi、流和取消、子进程、代理、TLS/HTTP/2、Worker/WASM 等；计算补齐适配层和所有运行时后的总成本。必要时保留 Bun，不能以不完整 shim 宣称兼容。 |
| 桌面框架 | 比较当前原生 shell 和系统 WebView、Wry/Tauri 类封装，以及可能的原生 UI 方案；必须能够承载原版 UI 和插件页面、系统托盘及所有平台功能，并实测 WebView 等子进程的整树内存和安装体积。 |
| 资源与内部架构 | 按实际 profile 比较流式传输、内存分配器、并发和缓冲上限、目录/配置索引、后台工作、静态资源压缩与按需加载；核算索引建立、更新和失败回退，而非只测热缓存。持久化或内部库的替换不得改变外部同步格式。 |

每个有前景的方案应记录：与上游同一版本的兼容范围及失败用例、实际依赖与打包方式、三平台支持、进程树资源和体验、预期跟进上游的差异与维护成本。先做能影响产品架构的对照，再尽快将胜出方案接入并通过完整回归；不要为了穷举而无限延长预研。

## 继续验证的入口

以下命令供接手者使用，按自己的工具链调整路径。`--offline` 需要依赖已缓存；当前环境的 Rust 工具链在 `/workspace/.tools/rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin`，Bun 测试文件在 `/workspace/.tools/bun-1.4.2/node_modules/@oven/bun-linux-x64/bin/bun`。测试不得读取真实用户凭据。

```sh
cargo test --manifest-path rust/gateway/Cargo.toml --locked --all-targets

MAGPIE_TEST_ROOT="$PWD" MAGPIE_TEST_BUN=/absolute/path/to/bun \
  cargo test --manifest-path rust/gateway/Cargo.toml --locked --lib \
  plugin_host::tests::actual_bun_host_real_plugins_rpc_credit_cancel_and_auth_notice \
  -- --ignored --exact --nocapture --test-threads=1

MAGPIE_TEST_ROOT="$PWD" MAGPIE_TEST_BUN=/absolute/path/to/bun \
  cargo test --manifest-path rust/gateway/Cargo.toml --locked --test plugin_http \
  -- --ignored --nocapture

python3 -B rust/gateway/tests/usage_bridge.py \
  --go /absolute/path/to/go --cargo /absolute/path/to/cargo --out /new/private/output

python3 -B build/lite/compat.py check
```

新版本、其他平台和产品接线后的测试必须重新执行。用户的目标是完整可交付产品，不是现有原型或这份交接文档。
