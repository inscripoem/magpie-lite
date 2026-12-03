# Linux 原生 Wayland 面板检查

旧 Lite 对照和主窗口优先候选各通过 5 项检查。两侧均先在主窗口的供应商编辑器输入合成草稿，调用 StatusNotifierItem 的 `Activate` 打开及关闭面板，通过 `magpie panel` 重开，再从托盘关闭。每次打开都读取了实际面板的无障碍内容，最后在原主窗口中读回完整草稿。[通过的 CI](https://github.com/inscripoem/magpie-lite/actions/runs/47022684382)

两侧在独立的 Sway 1.11 headless Pixman 会话运行，输出为 `HEADLESS-1`，分辨率 1280×720。会话禁用 XWayland，两个程序在所有检查点的可见视图均为 `xdg_shell`。主窗口容器 ID 各自全程保持为 5。两侧各记录了 62 个虚拟键盘协议事件，并通过 AT-SPI 核对供应商名称字段的精确值。[原始检查点及版本摘要](result.json)

本次工作流提交为 `a75d888769a18a77ef8ebe7cea205025fee5be41`，构建固定在 `c58e84cd95c8dcdeca178ef665a0eb23f9fc0ea2` 的旧 Lite 及其原面板 overlay。工具链为 Go 1.26.8、Bun 1.4.2、GTK 3.24.52 和 WebKitGTK 2.52.6。已下载工件并核对 SHA-256 `e85cf8f6561645b0ce65d889e859d52d903f806edd2aff59379cb5ecce7bc336`，两侧二进制摘要与 X11 配对实验一致。[完整工件](https://github.com/inscripoem/magpie-lite/actions/runs/47022684382/artifacts/15680336101)

首轮两侧都显示了原生 Wayland 主窗口并注册托盘项，随后在模拟键入时超时。第二轮等待 AX 焦点并放慢输入后，两侧都通过草稿键入和真实托盘打开面板，注入 Escape 隐藏时共同超时。最终检查覆盖托盘与命令行的面板生命周期。Wayland 的 Escape 行为、实际托盘宿主定位及首帧时延仍需对应场景的验证。[首轮键入记录](https://github.com/inscripoem/magpie-lite/actions/runs/47021148344) · [第二轮 Escape 记录](https://github.com/inscripoem/magpie-lite/actions/runs/47022005445)
