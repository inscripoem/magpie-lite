# 原生窗口运行时：下一阶段的实验边界

Linux 原生构建与实际渲染已经通过一次独立 Xvfb/D-Bus 冒烟检查。启动早期、空配置、没有 Bun 插件进程的快照约 492 MiB PSS，其中两个 WebKit WebProcess 与 NetworkProcess 合计约 322 MiB。它不是与原版的配对基准，不能当作轻量化收益；长时及真实负载仍需测量。[截图与边界](checks/2026-12-03/README.md)、[空闲回收诊断](benchmarks/2026-12-03-linux/README.md)均已保留。

这提供了比继续微调单次字符串复制更明确的实验方向：先分析原生窗口运行时，不先决定换语言。完全兼容、原生 IPC、插件页面、持久化格式和全部用户选择仍需保留。

## 已核实的源码

- 上游 `internal/gui/app.go` 在 Linux/Windows 启动时创建 main 与 panel。源码说明 macOS 已经支持首次使用时再创建，其余平台暂未这么做的原因是未在真实窗口中验证过。
- `internal/gui/lightweight_rule.go` 的 `panelOnFirstOpen`、`mainOnFirstOpen` 目前仅匹配 Darwin。panel 一旦在这台电脑用过，`makePanelAhead` 又会按条件预热，解决首次点击空白数秒的问题。不能只看冷启动占用而忽略首次打开延迟。
- `settings.Lightweight` 是原版已有的 `*bool` 字段，nil 为关闭；此前默认释放窗口曾导致每次打开太慢。不得偷偷更改用户该设置或丢弃尚未保存的页面状态。
- 固定依赖 Wails `v3.0.0-beta.24` 的 `pkg/application/linux_cgo_gtk3.go:windowNewWebview` 为每个窗口调用 `webkit_web_view_new_with_user_content_manager(manager)`。每个窗口有自己的 content manager、注入脚本、消息处理器和 window ID。

## 候选实验

1. 对 Linux 的首次窗口创建路径做隔离原型，复用原版已有的 make-again 与 pendingMain 逻辑。先验证首次显示、快速重复打开、关闭/重开、panel/main 切换和状态，再看整个进程树及首次打开延迟。默认源码暂未采用。
2. 研究 main 与 panel 是否能在保持独立页面、脚本消息管理器和 WebKit settings 的情况下使用 related-view，共享 WebKit 进程。必须限制在这两个内置 UI 窗口；远程页、登录页和其他插件窗口保持原先边界。弱引用不能额外延长已关闭窗口的生命，且需评估渲染进程故障隔离与并发行为。当前仅是候选，尚未实现或验证。

实验应使用固定模块文件的 Go overlay，或隔离工作树；不能直接修改全局模块缓存。构建前检查模块版本、原始源码摘要和变换锚点，更新 Wails 时重新审查。对照与候选使用相同原生构建参数、GTK/WebKit、窗口状态、账号/插件、5/30 并发与显示会话；同时报告首次绘制/重新打开时延、CPU、包大小、峰值和长时 PSS。

Linux 的一次窗口检查不能证明 Windows/macOS 行为。原生托盘、焦点、窗口销毁、登录/插件页面及后续更新链路都需在对应环境验证。任何候选在有完整行为验证和净资源收益前，均不接管默认路径。Rust 仍可用于确有收益的边界；新增 Rust 外壳而继续常驻全部旧运行时，不构成资源收益证明。
