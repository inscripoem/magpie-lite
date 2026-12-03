# Windows 原生进程组采样烟测

手动触发 [Lite Windows footprint probe](../../../../.github/workflows/lite-windows-footprint-probe.yml)。它在一台 GitHub 托管 Windows runner 上用相同的 Go 和 Windows 原生发行配方构建锁定的 Magpie 与 Lite，再用 Bun 1.4.2 和两个本地合成供应商各跑一轮 5 并发。也可以选择 `same-binary`，用两次独立的 Lite 启动验证采样方法。`app` 请求打开 Providers，`tray` 从托盘启动。源码、二进制、打包资源、采样工具摘要及实际 WebView2 文件版本都会随证据保存。

采样主值是归属进程的私有驻留工作集之和。私有提交量和逐进程工作集之和单独记录，后者可能重复计算共享页。这三项都采用 Windows 口径。应用先在临时便携目录中暂停创建，加入专有 Windows Job 后再启动。通过同一 Job、精确的 WebView2 profile 匹配（含其标准 `EBWebView` 子目录）和已核实的进程创建时间追踪进程。每个有效空闲和负载样本必须读取应用、Bun、WebView2 浏览器及渲染器的私有驻留量。[微软计数器说明](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex2) · [WebView2 进程模型](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/process-model)

日志输出样本数、进程角色、WebView2 版本及三项峰值。证据目录保留 `result.json`、每轮压缩采样和应用日志。流内容、事件数、结束标记和两个插件的请求分布校验均通过后，整轮才标为完成。此工作流验证测量方法能运行；正式性能比较需要同一平台 5/30 并发的多轮配对结果。由于发行程序会注册当前用户的 `magpie://` 关联，采样入口限定在托管的临时 Windows runner。
