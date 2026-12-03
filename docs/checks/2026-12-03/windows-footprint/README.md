# Windows 原生应用内存烟测

运行 `47018645472` 在同一台 Windows Server 2025 x64 GitHub runner 上比较固定上游 `f2bc054267f7` 与 Lite `f1b49ef2bcd1`。两份原生发行程序使用 Go 1.26.8、Bun 1.4.2 和同一 WebView2 `157.0.4341.60`，依次通过 `app providers` 启动。每份程序各完成 5 条并发 SSE 请求，逐条核对 4 MiB 正文摘要、事件数和结束标记。夹具配置四个合成账号，本轮在两个插件上各使用一个账号，分别接收三条和两条请求。[运行记录](https://github.com/inscripoem/magpie-lite/actions/runs/47018645472)

每侧有 19 个空闲样本和 15 个负载样本。每个样本均覆盖 Magpie、Bun、WebView2 浏览器与渲染器。负载样本也观测到 WebView2 utility、GPU、crashpad 进程及 Windows conhost，本轮观察到的进程均属于各自的 Windows Job。主指标为归属进程的私有驻留工作集之和。私有提交量和可重复计算共享页的逐进程工作集之和单独记载。[采样说明](../../../../build/lite/experiments/windows-footprint/README.md)

| Windows 进程组指标（MiB） | 固定上游 | Lite |
| --- | ---: | ---: |
| 空闲私有驻留中位数 | 239.08 | 244.30 |
| 负载私有驻留峰值 | 298.59 | 291.65 |
| 负载私有提交峰值 | 591.03 | 585.20 |
| 负载逐进程工作集之和的峰值 | 619.39 | 616.04 |

本轮负载私有驻留峰值相差 −6.94 MiB，空闲中位数相差 +5.22 MiB。两侧各自的负载峰值样本中，WebView2 约占 154 MiB。Magpie 主进程从 69.59 MiB 变为 68.55 MiB，Bun 从 74.61 MiB 变为 68.64 MiB。Windows amd64 可执行文件从 113,165,824 字节降到 109,840,896 字节，降幅 2.94%。这一轮使用固定先后顺序。内存与延迟差异的稳定性需要多轮配对测量。[核验数据](app-47018645472.json)

首次运行 `47017400366` 构建了固定上游与 Lite `78c6d9fd0667`，在上游的请求和采样完成后，清理 WebView2 时遇到 `TerminateProcess` 的 `WinError 5`，流程在进入 Lite 测量前退出。采样器从 `e635f5556a40` 起等待已确认的 Job 子进程退出，只有进程句柄收到退出信号才接受终止调用的错误。随后两侧均通过清理步骤。[首次运行](https://github.com/inscripoem/magpie-lite/actions/runs/47017400366) · [首次证据](https://github.com/inscripoem/magpie-lite/actions/runs/47017400366/artifacts/15677849266)

成功归档 ZIP 的 SHA-256 为 `82ebbc1c299f6e5146aa8d66aab58e8f2498b8cf6b1e3de35561a8afdf97658d`。核验时验证了 ZIP 摘要，并逐样本重算两侧的计数器。仓库内保留构建来源、夹具摘要和汇总数据。原始进程样本、日志和构建记录保存在 GitHub 归档。[原始证据](https://github.com/inscripoem/magpie-lite/actions/runs/47018645472/artifacts/15678092843)
