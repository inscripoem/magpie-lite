# macOS 和 Windows 原生窗口检查

在已登录的桌面会话中，用仓库指定的 Go 版本运行检查。

```sh
go mod download
python build/lite/native_platform.py --report dist/checks/native-platform
```

也可以手动触发 GitHub Actions 的 `Lite native windows` 工作流。两个 job 分别在 macOS 和 Windows 上运行，保存 `result.json`、Go 事件和 stderr。运行测试时使用临时 HOME 和现有的 Go 缓存。检查 macOS 需要 Xcode 的 C 工具链，Windows 需要 WebView2 Runtime。

macOS 用 AppKit 打开真实的 WKWebView，检查托盘面板的按需创建与预热、面板关闭后重新显示、隐藏主窗口与面板时页面停止动画，以及插件 iframe 的样式和脚本。Windows 用真实的 WebView2 验证重启交接后页面能加载，并且已最小化的窗口能回到任务栏、恢复后页面可见。

`passed` 要求所选测试及子用例产生活跃的通过事件。会话限制导致跳过，或预期用例缺失，会记为 `incomplete` 并退出 2。编译、读取结果或测试失败会记为 `failed`。可查看测试输出确定是否需要在交互式桌面复验。这组测试使用上游原生宿主和本地 fixture 页，打包产物、全部 UI 和资源指标另有检查。
