# macOS 和 Windows 原生窗口检查

在已登录的桌面会话中，用仓库指定的 Go 版本运行检查。

```sh
go mod download
python build/lite/native_platform.py --report dist/checks/native-platform
```

也可以手动触发 GitHub Actions 的 `Lite native windows` 工作流。两个 job 分别在 macOS 和 Windows 上运行，保存 `result.json`、Go 事件和 stderr。运行测试时使用临时 HOME 和现有的 Go 缓存。检查 macOS 需要 Xcode 的 C 工具链，Windows 需要 WebView2 Runtime。

macOS 用 AppKit 打开真实的 WKWebView，检查托盘面板的按需创建与预热、面板关闭后重新显示、隐藏主窗口与面板时页面停止动画，以及插件 iframe 的样式和脚本。Windows 用真实的 WebView2 验证重启交接后页面能加载，并且已最小化的窗口能回到任务栏、恢复后页面可见。

`passed` 要求所选测试及子用例均通过。会话限制导致跳过，或预期用例缺失，会记为 `incomplete` 并退出 2。编译、读取结果或测试失败会记为 `failed`。这组测试使用上游原生宿主和本地测试页，打包产物与资源指标由各自的验证工具记录。

Windows 检查失败时，工作流会在同一个 runner 上以相同命令复测 `lite-upstream.json` 锁定的原版提交。两个记录分别位于 `lite` 和 `upstream` 子目录，都会记录实际执行的提交和退码。

`270b178f5` 的 `restore_experiment` 工作流用于重现旧版交接留下的最小化窗口。它在锁定的原版和独立 Lite 工作树分别运行诊断与修复。现在默认原生检查覆盖这项恢复行为，[实验与合入记录](../../docs/checks/2026-12-03/README.md#macos-与-windows-原生专项)保留具体结果。
