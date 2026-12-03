# 开发验证记录

上游基线为 `f2bc054267f7e2ea024f1b327b09e99059d20f5c`。`lite-upstream.json` 记录插件回复解码后的重复文本释放与 Linux 主窗口按需创建涉及的源码摘要。下列已结束的运行各自注明覆盖范围。

## Linux 默认主窗口按需创建

旧 Lite 的原生二进制运行新检查时，真实打开面板后仍有两个 WebKit 内容进程，检查因 `expected one panel renderer before opening main, found 2` 失败。[旧版失败记录](native-main-on-demand-red.json)。仅查 X11 窗口 ID 无法发现已加载但未显示的 GtkWindow，最终验证同时观察内容进程和实际窗口行为。

新构建的 [英文](native-main-on-demand-en.json)和[中文](native-main-on-demand-zh.json)检查各 12 项通过、退出 0。操作包括托盘显示面板、Escape/Alt+F4 关闭与重开、此时仅一个 WebKit 内容进程，再由真实 CLI 打开 Providers，输入未保存草稿并隐藏 65 秒，随后验证草稿和窗口 ID 保留。显式开启 Lightweight 后，窗口确实销毁且可重建。网关贯穿各阶段可用。另有[三组首次打开配对](native-main-on-demand-timing.json)和[双插件 5/30 并发资源对照](../../benchmarks/2026-12-03-linux/README.md#默认-linux-桌面主窗口按需创建)。当前验证覆盖 Linux Xvfb 的 GTK 3，Wayland 实机行为仍待验证。

默认实现提交 `fa140f858433e1ad79c655a7539caf5900e6ecb3` 的[三平台 CI](https://github.com/inscripoem/magpie-lite/actions/runs/47013383321)全部通过。Linux 真实原生检查启用了一个面板内容进程的断言，英文、中文分别 12 项通过、退出 0。[英文结果](native-main-on-demand-ci-en.json) · [中文结果](native-main-on-demand-ci-zh.json)。

## macOS 与 Windows 原生专项

[运行 47013805859](https://github.com/inscripoem/magpie-lite/actions/runs/47013805859)中，macOS 的 5 项原生 AppKit/WKWebView 检查全部通过，覆盖托盘面板预热、关闭重开、隐藏页面的可见状态和插件 iframe。[macOS 结果](macos-47013805859.json)。

Windows 同一个 2025 x64 runner 上，[Lite](windows-47013805859-lite.json)和[固定上游](windows-47013805859-upstream.json)的真实 WebView2 交接测试均通过快、慢两种加载流程。已显示窗口的恢复通过；从最小化及最大化后最小化恢复的两个子用例均在两侧失败，原因是页面未报告可见。这两个失败涉及旧版传递最小化状态的升级路径，报告保留实际失败。[原生检查复现工具](../../../build/lite/README-native-platform.md)。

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

## 可重复的 Linux 原生生命周期检查

新增 [`native_check.py`](../../../build/lite/native_check.py)、[私有桌面夹具与运行说明](../../../build/lite/README-native.md)。程序自己创建 Xvfb/D-Bus/Openbox，会话与应用使用临时 HOME，保留 WebKit sandbox；本轮 Docker 使用 UID 1000、`--network none`。通过真正的托盘 `Activate`、Escape、窗口管理器 Alt+F4、键盘输入和实际 WebKit 无障碍内容读取，验证窗口及未保存输入。未改产品默认运行时或原型补丁。

| 构建 | 语言 | 隐藏草稿时长 | 已结束检查 | 原始结果 |
| --- | --- | ---: | ---: | --- |
| 当前 Lite 原生 | en | 65 秒 | 11/11，退出 0 | [JSON](native-lifecycle-current-en.json) |
| 首次创建 + 空指针保护原型 | en | 65 秒 | 11/11，退出 0 | [JSON](native-lifecycle-first-open-en.json) |
| 当前 Lite 原生 | zh | 立即重开 | 11/11，退出 0 | [JSON](native-lifecycle-current-zh.json) |
| 首次创建 + 空指针保护原型 | zh | 立即重开 | 11/11，退出 0 | [JSON](native-lifecycle-first-open-zh.json) |

这 44 项检查包含首次面板内容、Escape/窗口管理器关闭后重开、主窗口及真实供应商表单、未保存名称输入、隐藏重开后的草稿与相同窗口 ID、实际 Cancel/Discard 确认，以及显式开启原有轻量模式后的窗口销毁和面板/主窗口重建。每个阶段检查网关仍可回答模型查询。英文覆盖超过两个 30 秒周期的轻量模式关闭状态；中文本地运行没有该隐藏等待。所有轻量模式开启的运行均等待真实产品计时器，未缩短计时或模拟销毁。[65 秒后保留的草稿](native-retained-draft.png)。

原型使用基础首次创建补丁，**没有**加入额外 `WindowLoadFinished` 等待；此前资源基准标记为 v2，两个实验版本不可混称同一次完整验收。该夹具为空配置，没有真实供应商或 Bun 插件流量，不能替代并发/插件检查。

截图复查发现初版夹具只有 DejaVu，中文显示方框；上述中文结果仅计语义/状态，不计视觉验收。[缺字截图](native-main-rebuilt-zh-missing-font.png)保留。测试夹具补上 Noto CJK 后，两侧又完成基础流程各 7 项：[当前构建](native-lifecycle-current-zh-fonts.json)、[首次创建原型](native-lifecycle-first-open-zh-fonts.json)，均退出 0；已复查[正确中文截图](native-providers-zh.png)。这两轮不含长时等待或轻量模式销毁，字体依赖只属于开发夹具。

首次面板 AX 内容就绪单次观测：对照 en/zh 为约 362/459 ms，原型约 1,401/1,313 ms。它包括进程/无障碍观察开销，**不是纯首帧时间或稳健性能基准**。该差距要求继续测量实际绘制、重复运行与历史预热行为，不能只报告 RAM 减少。

工具改进过程中，初版未处理文本接口与未保存离开确认，曾失败；强制禁用所有无障碍缓存的尝试停滞并被终止，未采用、未计作通过。最终使用实际键盘输入、应用自己的 Cancel/Discard 路径、事件处理及已销毁节点识别。X 连接读取失败不能当作窗口关闭：这个检查在放宽错误判定的变体上真实失败（`RuntimeError not raised`），恢复后全部 8 项 Python 工具检查通过。结果目录不可复用旧通过数据，外层会话退出失败会将结果标成失败，并设整轮超时上限。

CI 新增 Linux 原生 en/zh 草稿保留与轻量模式生命周期检查，使用系统 Python 的 pyatspi。后续完成的真实远程结果见下节。Wayland、真实托盘物理点击、快速重复操作、其他用户设置/插件窗口及 macOS/Windows 原生行为仍未验收，原型继续未启用。

## 原生验收加入 CI 后：三平台全部通过

[运行 47009776193](https://github.com/inscripoem/magpie-lite/actions/runs/47009776193)，提交 `858fb0581cd7d1179a4fe793648bcfb934562451`：三个 job 均结束且成功。原有源码/工具/Go 回归、同规格 CLI 构建、Unicode 加密备份双向往返、Chromium/WebKit 打包 UI、完整原生构建均通过。新增 Linux 原生流程在[英文](native-ci-en.json)和[中文](native-ci-zh.json)下各 11 项通过、退出 0，均包含隐藏 65 秒、真实丢弃草稿确认、显式开启原有 Lightweight 后的销毁/重建。使用 runner 的原生 GTK/WebKit、Python 3.14.4 和私有 Xvfb/D-Bus，会话为空合成配置，不含真实供应商或插件流量。

此前运行 `47007388548` 的 Linux 新增步骤失败；增加直接日志输出后的 `47008948192` 在四个托盘/面板阶段通过后，等待 Providers 控件超时。后者已确认失败的 Linux 日志得到保留，其余重复 job 为让新轮执行而取消，整轮不是通过记录。验收工具随后按 AT-SPI 枚举识别角色，避免依赖库提供的角色名称，并保留失败时的窗口/无障碍诊断。此改动通过本地真实七步流程，之后上述完整远程 en/zh 流程通过。未修改产品窗口逻辑或放宽成功判定。Python 工具共 9 项通过，actionlint v1.7.12 与源码保护通过。

这些原生交互结果只来自 Linux；macOS/Windows 的通过范围仍是构建、备份与打包浏览器等检查。首次创建窗口和 SSE 缓冲复用仍是未应用的实验，不能将本轮绿色 CI 用作它们的跨平台验收。

## 原版与 Lite 实际 WebDAV 双向交换

Linux 上用 Go 1.26.8 的固定上游、Lite 两个 CLI 二进制与本机 rclone v1.60.1-DEV，分别让原版、Lite 在独立的临时 WebDAV 目录创建加密备份。两组都完成初次加入、向对侧同步语言与 Unicode 供应商名称、反向写入并取回。真实 CLI 验证多 key、模型、headers、Unicode 插件选项、OAuth 凭据以及两端不同的 Lightweight 偏好，检查远端更新的文件不含合成凭据明文。`python3 -O` 运行退出 0，同批两方向本地加密备份往返也通过。[复现命令](../../lite-development.md#验证)。

测试使用回环、Basic 认证、rclone ETag 和临时 HOME，覆盖 WebDAV 设置、提供商与所选登录数据。[运行 47012560365](https://github.com/inscripoem/magpie-lite/actions/runs/47012560365)三平台矩阵结束且成功，Linux WebDAV 步骤通过。全部历史格式、同步库和使用记录仍需额外验收。

## 原版与 Lite 实际 S3 和 GitHub 双向交换

相同的固定上游和 Lite CLI 在 Linux 上经 `python3 -O` 分别运行 S3、GitHub 夹具，两种首次写入顺序均通过。每方通过真实 CLI 修改 Unicode 供应商名称和语言、写入加密文件，另一方同步取回。模型、请求头、多 key、插件选项、合成 OAuth 凭据与各自的 Lightweight 偏好得到保留；错误口令会拒绝读取，并保持远端字节原样。

S3 夹具核验 SigV4、首次 `If-None-Match`、后续 `If-Match` 及 ETag 读取。GitHub 夹具使用临时裸 Git 仓库，逐次检查首次 Contents 写入和两个数据更新经过的非强制 ref 提交。两项工具退出码均为 0。[二进制摘要和原始输出](s3-github-roundtrip.json) · [夹具及限制](../../../build/lite/README-sync-fixtures.md)。

[运行 47013895356](https://github.com/inscripoem/magpie-lite/actions/runs/47013895356)已结束且三平台通过。S3 夹具实际在 Linux、macOS、Windows 上通过；WebDAV 和 GitHub CLI 夹具在 Linux 通过。

## SSE 缓冲复用隔离实验

[`bare-buffer.patch`](../../../build/lite/experiments/bare-buffer.patch) 未应用到默认源码。通过 Go overlay 加入候选及两个实验测试文件，参考读取器来自当前固定上游的 `sse_bare.go`，仅重命名符号以便同包对照。逐次检查输出、错误和底层读取时机，另检查普通 SSE 的分配次数，以及调用方保留已读完 reader 时的堆保留量。未改解析和裸错误识别，不截断大错误对象。

- [旧实现资源检查](bare-buffer-red.json)：两项真实失败，分别为 327 次分配及约 38.1 MB 的保留堆。
- [候选检查](bare-buffer-green.json)：336 项通过、零跳过、零失败，包含既有 Antigravity/Gemini 裸错误端到端检查。
- [候选 race](bare-buffer-race.json)：同样 336 项通过、零跳过、零失败。差分夹具后来将整段 scratch 的逐字节覆写换成相同字节的 `copy`，减少验证开销；产品候选及资源断言未改变。
- 等这些检查及两侧编译结束后，单独运行三轮 5/30 并发对照，12 轮全部校验通过。[完整资源结果与未采用原因](../../benchmarks/2026-12-03-linux/README.md#sse-输入与输出缓冲复用实验未启用)。

可在独立工作树应用补丁，使用 `verify.py --run '^(TestLiteBareBuffer.*|TestBareError.*|TestAntigravityBareErrorIsTheVendors|TestGeminiRelayBareError)$' ./internal/gateway` 重现候选检查，另加 `--race` 检查竞态。该补丁新增的运行时差异尚未进入 `lite-upstream.json`；保护检查应将其报告为未审查变更，不能用修改摘要来绕过兼容审查。原始测试日志位于 `/workspace/scratch/lite-bare-buffer`。

## 上游 18ce2cf1 插件宿主专项

合并 `eed6e9a5f` 后使用 Go 1.26.8、Bun 1.4.2 和隔离配置，普通与竞态检查各通过 31 项，零跳过。覆盖原有流控、取消、SOCKS 代理、新版按账号查询，以及真实宿主 100 MiB 普通响应、SSE 和慢读恢复。[普通模式](plugin-18ce-normal.json) · [竞态模式](plugin-18ce-race.json)

新版 `internal/gateway` 的供应商插件路由通过 239 个测试事件，零跳过。合入主窗口先开时延后面板的改动后，当前分支的四项启动策略复验通过。[供应商路由](plugin-18ce-gateway-routing.json) · [窗口策略](linux-18ce-window-policy.json)

锁定 `18ce2cf1` 后，真实 AppKit/WKWebView 专项通过 5 项，Windows/WebView2 专项通过 7 项，零跳过。Windows 的普通和最大化窗口均能从旧版交接的最小化状态恢复页面。[macOS 记录](macos-47019772488.json) · [Windows 记录](windows-47019772488.json) · [运行](https://github.com/inscripoem/magpie-lite/actions/runs/47019772488)

完整 Ubuntu 套件在 `04c0875ce` 首次检出两条窗口源码检查失败。应用继续在面板可见后通知页面放置方向，并在启动时保护未创建的主窗口和 macOS 标题栏。这两条检查已适配实际调用路径，隔离复跑均通过。应用运行时代码沿用已经验证的启动候选。[首次套件运行](https://github.com/inscripoem/magpie-lite/actions/runs/47020087572)

包含 Linux 面板按需创建的 `04c0875ce` 通过三平台原生构建。每个平台的 Chromium 和 WebKit 各通过 12 项。Linux 中英文的原生流程各通过 12 个检查点，包含隐藏 65 秒的草稿和 Lightweight 的释放与重建。[默认构建结果](default-runtime-47020087535.json)

Windows 托盘按需主窗口合入到 `ad728fb3b` 后，再次通过 Windows 全部 7 项与 macOS 全部 5 项原生检查，零跳过。[原生结果](native-platform-47024734246.json)
