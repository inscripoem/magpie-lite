# 开发验证记录

上游基线：`f2bc054267f7e2ea024f1b327b09e99059d20f5c`。工作树的运行时改动由 `lite-upstream.json` 中的 SHA-256 固定；只允许插件回复解码后的重复文本释放。以下为已结束的运行，不是完整兼容或正式发布验收。

## Linux Go 测试

- 首次未充分隔离环境的完整运行：110 个包通过、7 个包失败。失败涉及容器提示、umask、npm 环境、容器 PID 1 未回收 fixture 孤儿，以及 Bun 1.4.5 的 SOCKS CONNECT 表现。随后改进了测试隔离、容器内的测试断言，并使用上游指定的 Bun 1.4.2。未修改对应产品语义。
- [隔离后的完整运行](full-linux.json)：35,208 项通过、134 项跳过；116 个包通过、插件包失败。两个失败为 `TestTaggedReposFromTheBuiltList` 和 `TestReadmeFromTheKeptCopyBeforeNPM`。原因是 Lite 测试工具误将供二进制 fixture 使用的 `MAGPIE_PLUGIN_CATALOG=off` 传给上游测试，覆盖了测试自带的本地目录服务。
- 修正隔离工具，不再在 Go 测试中禁用目录，并单独按上游冻结锁准备 Pi 依赖。[整个插件包复跑](plugin-linux.json)：582 项通过、1 项跳过、0 失败。包含真实 Pi/OpenCode 混合插件检查、Pi 登录与请求检查，以及显式启用的 100 MiB 普通流、SSE、暂停后继续读取三种生产流量检查。
- 按包替换上述插件结果后，本轮完整覆盖合计 **35,216 项通过、131 项跳过、0 个未解决失败**，117 个有测试的包均有通过记录。这是完整运行加修正后的插件包复跑，不能描述成单次完整命令全绿。其余 23 个包没有测试文件。
- [插件 race 复查](plugin-race-linux.json)：38 项通过、1 项跳过、0 失败；使用真实 Bun 1.4.2，覆盖回复队列、头部/额度、慢读、取消及宿主流控。此 race 运行没有启用 100 MiB opt-in 用例。

Go 测试的原始 JSON 日志与 stderr 保存在本次工作区 `/workspace/scratch/lite-clean-full`、`lite-plugin-final`、`lite-plugin-race-final`，体积较大未加入源码。所有跳过项保留在 JSON 摘要，不计作通过。插件包唯一剩余跳过是 `TestRenewOtherHost`；其他包的跳过清单见完整摘要，不能据此宣称所有真实 agent/账号已验证。

## 构建、数据和资源

- Linux/amd64 CLI + 网关 + 打包浏览器 UI 构建通过；Linux `go vet -tags nogui ./...` 通过。
- Windows/amd64 原生代码 `CGO_ENABLED=0 go vet ./...` 和程序交叉构建通过。该开发检查未打包正式发布时的 ConPTY/console launcher，不等于 Windows 正式发行构建或运行通过；Lite 原生配方委托给上游完整 Windows release 配方。
- Darwin/arm64 的 `CGO_ENABLED=0` 无原生窗口 vet 最初暴露上游两个 tray 测试缺少 `cgo` 条件：测试调用的 AppKit 实现仅在 `darwin && cgo` 下存在。已为两个测试补上相同条件，之后 vet 与程序交叉构建通过；真实 macOS `cgo` 检查仍会执行它们，未删除测试。此交叉检查不证明 macOS 原生行为。
- 原版与 Lite 真实二进制加密备份已完成双向往返，含设置、提供商模型/headers/多 key、插件选项及 OAuth 凭据；在 Python `-O` 下也执行验证，避免 `assert` 被优化掉。未覆盖全部历史版本、全部同步后端或真实凭据。
- 组件资源回归在原实现上实际失败（保留冗余 Base64 文本），候选实现上通过；不等于总进程树内存下降。完整受控性能数据见 [资源报告](../../benchmarks/2026-12-03-linux/README.md)。

## 打包 UI 与工具

- 打包后 Chromium 回归：五种语言（en/zh/zh-TW/ja/de）、两种宽度（1100/420），共 11 项通过。实际检查脱敏详情展开、原值查看、返回，以及装饰媒体未加载。
- 删除共享 `xqd` 变量的错误包上，该回归出现真实 `ReferenceError`；正确包保留空状态及 DOM 锚点。
- 源码保护检查通过：2,912 个运行时/数据/资源文件、1 个明确审查的运行时差异。它不是行为兼容的替代品。
- Python 工具回归 4 项通过；新增两个 GitHub 工作流通过 actionlint v1.7.7 静态检查；已改动 Go 文件 gofmt 无输出、`git diff --check` 通过。
- 上游同步试移植：锁定基线到 `92f73f2e2980d2816d713737b5a3d7b6e2cbd306`，报告 6 个运行时契约文件和 16 个其他文件变化；当时的 Lite 差异补丁在隔离工作树中干净应用，候选的源码保护和 4 项资源/每账号插件缓存回归通过。该候选未执行完整验收，主仓库兼容基线未提升。这只验证了本次更新的跟进流程，不能保证以后没有冲突。

## 尚未执行或完成

本机缺少 Linux 原生 GTK/WebKitGTK 开发依赖；WebKit 引擎下载遭环境网络策略 403 拒绝。macOS/Windows 原生程序尚未实际运行，三平台 CI 尚未触发执行。真实供应商、多种不同插件的组合、完整桌面进程树、全部同步后端/历史格式、独立 Lite 发布与自更新链路仍未完成验收。工作流配置、交叉编译及保留源码均不能将这些项目计为通过。
