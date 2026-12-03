# 原生窗口运行时：下一阶段的实验边界

Lite 的 Linux 默认构建从托盘启动时按需创建主窗口。[与原版的配对](benchmarks/2026-12-03-linux/README.md#默认-linux-桌面主窗口按需创建)覆盖两种插件与真实 WebKit 进程。直接启动主窗口时，面板按需创建，常用面板按托盘和 Lightweight 偏好预热。[主窗口负载与面板首次打开](benchmarks/2026-12-03-linux/linux-panel-main-first/README.md)记录了资源和时延。下文同时延后两个窗口的原型是单独的历史实验。

Linux 原生构建与实际渲染已经通过独立 Xvfb/D-Bus 冒烟检查。启动早期、空配置、没有 Bun 插件进程的快照约 492 MiB PSS，其中两个 WebKit WebProcess 与 NetworkProcess 合计约 322 MiB；一分钟后仍约 459 MiB。后续在 Openbox 与托盘 watcher 夹具下完成了首次创建窗口的隔离原型，并对托盘/主窗口两种状态执行 5/30 并发测量。原型仍未启用，不能当作已发布的 Lite 收益。[截图与边界](checks/2026-12-03/README.md)、[原始资源数据](benchmarks/2026-12-03-linux/README.md)均已保留。

这提供了比继续微调单次字符串复制更明确的实验方向：先分析原生窗口运行时，不先决定换语言。完全兼容、原生 IPC、插件页面、持久化格式和全部用户选择仍需保留。

## 已核实的源码

- 上游 `internal/gui/app.go` 在 Linux/Windows 启动时创建 main 与 panel。源码说明 macOS 已经支持首次使用时再创建，其余平台暂未这么做的原因是未在真实窗口中验证过。
- `internal/gui/lightweight_rule.go` 的 `panelOnFirstOpen`、`mainOnFirstOpen` 在实验所用原版中匹配 Darwin。panel 一旦在这台电脑用过，`makePanelAhead` 又会按条件预热，解决首次点击空白数秒的问题。不能只看冷启动占用而忽略首次打开延迟。
- `settings.Lightweight` 是原版已有的 `*bool` 字段，nil 为关闭；此前默认释放窗口曾导致每次打开太慢。不得偷偷更改用户该设置或丢弃尚未保存的页面状态。
- 固定依赖 Wails `v3.0.0-beta.24` 的 `pkg/application/linux_cgo_gtk3.go:windowNewWebview` 为每个窗口调用 `webkit_web_view_new_with_user_content_manager(manager)`。每个窗口有自己的 content manager、注入脚本、消息处理器和 window ID。

## 候选实验

1. 对 Linux 的首次窗口创建路径做隔离原型，复用原版已有的 make-again 与 pendingMain 逻辑。先验证首次显示、快速重复打开、关闭/重开、panel/main 切换和状态，再看整个进程树及首次打开延迟。后续采用了分别覆盖托盘启动和主窗口启动的改动。
2. `related-view` 已在实际 WebKitGTK 合成窗口中验证。两种创建顺序下，两窗共享少约 30–33 MiB PSS。独立的消息管理器保留了各自的文档输入，但共享时面板渲染崩溃会连带主窗口失效。默认构建保留各自的渲染进程。[实验源码、过程与原始结果](checks/2026-12-03/webkit-related-view.md)。

## 首次创建原型的结果

仅修改两个首次创建谓词，会在 Linux 启动时访问空主窗口并真实崩溃：`plainTitlebar(h.main)`。在隔离 overlay 内为该启动调用补上 `h.main != nil` 条件后，托盘启动、通过真实 D-Bus Activate 接口三次显示/隐藏面板、第二次启动唤起 Providers 主窗口均有截图。未强制开启 Lightweight，没有销毁已使用窗口或改动用户设置。[原始交互快照](checks/2026-12-03/native-first-open.json)记录了这一失败与修正。

曾将截图预览误判为只绘制了页脚；复查原始 PPM 像素及 PNG 后，带空指针保护的版本在首次和第三次打开均完整绘制，与另一个增加 `WindowLoadFinished` 等待的 v2 版本逐像素一致。因此没有证据将额外等待称为渲染修复，不能据此增加默认延迟。两个变体都仍是实验；[基础补丁](../build/lite/experiments/native-first-open.patch)和[额外等待补丁](../build/lite/experiments/native-first-open-load-wait.patch)分开保存。

资源负载使用 v2：一个真实 Bun 插件宿主、三个合成账号、每次 4 MiB SSE、5/30 并发，每侧三轮并交替顺序。仅托盘时，30 并发峰值 PSS 的三轮中位数从约 788 降至 428 MiB；主窗口已打开且面板未使用时从约 805 降至 710 MiB。对照是当前 Lite 原生构建，不能标为未修改上游。全部流的内容、事件数量及结束均校验；完整指标与限制见[测量报告](benchmarks/2026-12-03-linux/README.md)。

收益依赖窗口使用状态：两个窗口都用过后，该策略会保留它们，单次空配置交互快照中两侧回到相近量级。后续已用[可重复原生夹具](../build/lite/README-native.md)验证窗口管理器关闭/重开、未保存草稿保留，以及用户显式开启 Lightweight 后的实际销毁与重建；[结果与限制](checks/2026-12-03/README.md)已保存。首次绘制、真实托盘物理点击、快速重复操作、Wayland、插件窗口和更多用户设置仍需覆盖。现有上游测试还固定了 Linux 提前创建的策略，实验尚未完成相应测试更新及完整回归。

新的单轮观测也暴露了首次使用成本：英文和中文下，对照的首次面板 AX 内容可见约 362/459 ms，首次创建原型约 1,401/1,313 ms。它包含无障碍及进程观察开销，不是纯首帧基准；主窗口指标也不能据单轮就判断速度。仍需测量实际绘制、重复运行及已有面板使用历史的启动行为，评估原版预热路径。原型继续保持未启用，不能以部分状态的 RAM 收益掩盖打开时延。

实验应使用固定模块文件的 Go overlay，或隔离工作树；不能直接修改全局模块缓存。构建前检查模块版本、原始源码摘要和变换锚点，更新 Wails 时重新审查。对照与候选使用相同原生构建参数、GTK/WebKit、窗口状态、账号/插件、5/30 并发与显示会话；同时报告首次绘制/重新打开时延、CPU、包大小、峰值和长时 PSS。

Linux 的一次窗口检查不能证明 Windows/macOS 行为。原生托盘、焦点、窗口销毁、登录/插件页面及后续更新链路都需在对应环境验证。任何候选在有完整行为验证和净资源收益前，均不接管默认路径。Rust 仍可用于确有收益的边界；新增 Rust 外壳而继续常驻全部旧运行时，不构成资源收益证明。
