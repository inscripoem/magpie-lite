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

本机 Playwright 的 WebKit 引擎下载遭环境网络策略 403 拒绝；随后远程 CI 的实际结果见下文。macOS/Windows 原生程序尚未实际运行。真实供应商、多种不同插件的组合、原版/候选完整桌面进程树配对、全部同步后端/历史格式、独立 Lite 发布与自更新链路仍未完成验收。工作流配置、交叉编译及保留源码均不能将这些项目计为通过。

## 后续补充：Linux 原生构建与窗口

通过任务的 rootless Docker，使用 Debian bookworm 的 GTK 3/WebKitGTK 4.1 开发包与已有 Go 1.26.8，运行上游 `release-linux` 配方（Lite `ASSET_FLAGS=--lite`）完成原生构建。未修改默认运行时代码或关闭 WebKit sandbox。构建先遇到容器 UID 的 Git ownership 检查，改用与工作区一致的 UID 1000 后通过；只读模块缓存的一条 stat-cache 写入警告未阻止构建。

程序随后在 UID 1000、独立 Xvfb 和 D-Bus 会话、临时 HOME 内运行 `app providers`，网关就绪，实际 WebKit 页面已显示提供商列表。[原生窗口截图](native-linux.png)与[进程快照](native-linux-processes.json)已保存。快照中 Go 主进程、两个 WebKit WebProcess 和 NetworkProcess 合计约 492 MiB。这是启动早期的一次空配置快照，不是同负载性能对照，也未验证托盘点击：Xvfb 会话没有 KDE StatusNotifierWatcher，日志明确记录了缺失。

验证分支 `work` 已推送到 `inscripoem/magpie-lite`；首次推送因浅克隆缺少父提交被拒，补齐上游历史后成功。已将继承的发布、镜像发布、发行说明和 PR 预览写入流程限制到 `yetone/magpie`，避免 Lite 验证触发那些写入。最初 GitHub 暂时返回 0 个工作流/运行，读取 Actions 权限设置返回 HTTP 403；后续真实运行已经出现，该权限错误没有阻止 CI。

采样工具增加了线程失败传播：若子进程内存读取失败，不能发布此前的部分数据。新增检查在旧工具上真实失败（采样线程已异常退出，但结果仍被返回），修复后 Python 工具共 5 项通过。修改的工作流通过 actionlint v1.7.12 检查，但保留了一个明确的上游字段例外：工具尚不识别原有 `actions/checkout@v4` 的 `allow-unsafe-pr-checkout` 输入。该字段未改动，且其整个预览写入工作流在 Lite 中被仓库条件禁用。

同一原生环境又完成一次较长空闲诊断，仍为空配置、没有 Bun 宿主、不启用额外回收。初始快照后第 10–60 秒，整棵进程树为 458–467 MiB PSS；末次约 459 MiB，其中 Go 约 172 MiB、WebKit 合计约 287 MiB。[原始采样及边界](native-linux-idle.json)。可见启动后的部分页面内存已经归还，但 WebKit 的主要占用在这一分钟仍然存在。该检查没有 StatusNotifierWatcher 或完整窗口管理器，也没有 5/30 并发，不是上游对照。

## 真实远程 CI：首次跨平台结果

[运行 46986728574](https://github.com/inscripoem/magpie-lite/actions/runs/46986728574) 的 macOS 与 Linux job 全部通过：固定源码检查、资源回归、原版/Lite CLI 编译、真实加密备份双向往返、Chromium 和 WebKit 打包 UI、委托上游配方的原生构建。Windows 的源码/回归通过，Lite CLI 编译时遇到 build tags 未整体引用，`conptypair` 被当作包名；已在 `b2b38c3da` 修正。

[运行 46990961316](https://github.com/inscripoem/magpie-lite/actions/runs/46990961316) 的 macOS 与 Linux 再次全部通过。Windows 的 Lite CLI 已编译成功，但随后对照版使用的原始上游 `footprint-overlay.sh` 将 Windows GOROOT 直接写入 JSON，出现 `invalid character 'h' in string escape code`。此替换只涉及 Darwin 文件，在 Windows 不生效；`6cd1c95d5` 仅为 Windows 对照构建传入 `OVERLAY=`，Mac 保留原补丁。此失败运行的 Windows 备份、浏览器、桌面构建步骤未执行，不能记为通过。

上述远程原生构建不是原生窗口/托盘运行检查，也不是全套上游 Go 测试。各 job 有意跳过不属于其系统的 Linux 依赖安装；Python 工具在非 Linux 系统跳过 Linux `/proc` 采样用例。

## 三平台 CI：修正后全部通过

[运行 46995013322](https://github.com/inscripoem/magpie-lite/actions/runs/46995013322)，提交 `c2fcecd979d96b364fdda4ca6727f9e07ca4414f`：macOS、Linux、Windows 的 job 均已结束且成功。实际完成源码检查、工具检查、3 项 buffer/asset 回归、原版/Lite CLI 编译、两个方向的加密备份往返、Chromium 与 WebKit 各 11 项打包 UI 检查、上游原生桌面构建配方。Windows 桌面配方同时构建 amd64/arm64，保留 ConPTY、console launcher 与原生资源；Mac/Linux 运行各自 runner 的原生架构。

此前 Windows 对照编译修好后，旧往返脚本第一方向已经完成，却在输出进度的 Unicode 箭头时遇到 cp1252 `UnicodeEncodeError`，第二方向未执行。该错误在本机设置 cp1252 stdout 时也真实复现。`c2fcecd97` 使用 ASCII-safe 进度、显式 UTF-8 文件/子进程读写，并增加中文/日文/emoji 提供商名称、Unicode 布尔插件选项 key 的保留检查；两方向在本机 ASCII locale、cp1252 stdout、`python -O` 下通过，随后在三个原生 CI 系统上实际通过。没有修改产品存储格式。

这不是完整原生交互或供应商/插件/同步后端验收。工作流测试的是默认候选；下述首次创建窗口补丁没有进入这些绿色构建。

## 原生首次创建窗口：隔离实验

在加入 Openbox 和本地 StatusNotifierWatcher 后，通过实际托盘 D-Bus Activate 接口执行三次显示/隐藏，再由第二次启动唤起 Providers 主窗口。原型第一次只改两个创建条件，在空主窗口的标题栏初始化处真实崩溃；补空指针保护后，已保存[当前版本面板](native-panel-current.png)、[原型首次打开](native-panel-first-open.png)及[全部进程快照](native-first-open.json)。未改默认源码或用户的 Lightweight 设置。

截图预览曾被误判为只绘制页脚。复查原始 PPM/PNG 后，带空指针保护的原型和额外等待加载的 v2 首次面板逐像素一致，第三次打开也完整；没有得到额外等待必要性的证据。记录中已纠正，不将误判列为应用故障或修复成果。

v2 又完成仅托盘、主窗口打开且面板未使用两种状态的真实 Bun/三个合成账号/5 与 30 并发测试，合计 24 轮，流内容全部校验。程序进程树 PSS 有与窗口状态相关的减少，详见[资源数据及限制](../../benchmarks/2026-12-03-linux/README.md)。首次绘制、销毁重建、未保存状态、Wayland、更多插件组合等尚未验收，补丁保持未采用。
