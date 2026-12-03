# Windows 旧版最小化窗口恢复

旧版升级时可能交接最小化状态。应用先将主窗口放到任务栏，用户恢复它时页面应显示出来。Windows Server 2025 x64 上的原生 WebView2 测试在同一个 runner 复现了 Lite `10dacd9d1` 和固定上游 `f2bc0542` 的相同故障。普通窗口和最大化窗口从最小化恢复后，页面均未报告可见。两侧退出码均为 1。[对照运行](https://github.com/inscripoem/magpie-lite/actions/runs/47013805859) · [Lite 结果](windows-47013805859-lite.json) · [上游结果](windows-47013805859-upstream.json)

在对照原版加入只读探针后，两个失败用例里的原生 HWND 均已可见且脱离最小化，WebView2 已完成页面导航。控制器的 `IsVisible` 仍为 0，Wails 的 `windowShown` 和 `showRequested` 均为 false。渲染器继续回报了十次状态，最后一次仍为 `hidden`。Wails 依赖这两个显示标记在系统恢复窗口时重新显示控制器，直接调用 `SetWindowPlacement` 将窗口放到任务栏时没有设置它们。[探针结果](windows-47014972872-restore-diagnostic.json)

恢复候选在独立检出的 Lite `270b178f5` 应用了单文件补丁。首次恢复时，主线程确认同一个原生窗口已经可见并脱离最小化，然后通过已有的安静显示路径将状态交回 Wails。五个子用例均通过，连同两个父测试共七个通过事件，零跳过，退出 0。实验 job 继续保留上游探针的失败状态。[实验运行](https://github.com/inscripoem/magpie-lite/actions/runs/47014972872) · [候选结果](windows-47014972872-restore-candidate.json) · [补丁](../../../build/lite/experiments/windows-restore-candidate.patch)

| 原生用例 | 固定上游与探针 | 独立修复候选 |
| --- | --- | --- |
| 普通最小化后恢复 | 页面仍隐藏 | 通过，2.54 秒 |
| 最大化后最小化再恢复 | 页面仍隐藏 | 通过，1.68 秒 |
| 已显示窗口的状态 | 通过 | 通过，0.61 秒 |
| 等旧 WebView 退出后启动 | 通过 | 通过，3.45 秒 |
| 等退出较慢的旧 WebView | 通过 | 通过，28.35 秒 |

这些耗时取自该次测试的完整子用例，覆盖进程启动和等待条件。原生交互范围限于该 Windows runner 和本地测试页。工作流启动方式及失败处理见[复现说明](../../../build/lite/README-native-platform.md)。

正式合入提交 `55899385a7b474408a3c99a4d427f7547f13bff3` 后，常规 Windows 原生流程再次通过五个子用例和两个父测试，零跳过，退出 0。普通和最大化窗口恢复用例分别用时 8.64 秒和 1.79 秒。原版对照步骤按条件跳过。同一提交的 macOS 26.7.2 arm64 原生检查通过全部五项，零跳过，退出 0。[正式验证运行](https://github.com/inscripoem/magpie-lite/actions/runs/47016130188) · [Windows 结果](windows-47016130188.json) · [macOS 结果](macos-47016130188.json)
