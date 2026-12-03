# macOS 完整目录的原生名单窗口预算

[已完成运行](https://github.com/inscripoem/magpie-lite/actions/runs/47068560364)来自 `0d1a1a11fb5fcfc4fe5ee60cc10fb5667c3135de`。ZIP 的字节数、SHA-256 和 CRC 已独立核对。[产物身份](artifact.json) · [逐项复核](verification.json) · [原始汇总](native-providers-30/summary.json)

| 轮次 | 30 并发 footprint 峰值 | 同一峰值的 Rust / Bun / Python Tk |
| --- | ---: | ---: |
| 1 | 117.82 MB | 4.60 / 77.09 / 36.13 MB |
| 2 | 121.15 MB | 4.64 / 81.40 / 35.11 MB |
| 3 | 127.92 MB | 4.69 / 86.94 / 36.29 MB |

峰值中位为 121,148,736 字节，最高为 127,915,328 字节。完整目录在这个范围下尚未达到 100,000,000 字节参考线。每轮 resident 总和的采样峰值分别为 284.67、296.26、296.99 MB，另存于原始结果；footprint 与 resident 含义不同。

范围是 macOS 26.7.2 arm64 上的 Rust 组合网关、Bun 1.4.2 和 Python/Tk Providers 名单窗口，以及这两棵应用进程树的全部后代。这个名单夹具不包含完整上游前端。它使用完整 Models.dev 目录、两个仓库插件、四个合成账号和环回供应商。Python/Tk 解释器也计入总和，共享系统 WindowServer 不计入。指标是 `proc_pid_rusage` 的 `ri_phys_footprint` 之和，不能直接当作 Linux PSS。

三轮共 90 条计分流，每条 4 MiB、1,024 个内容事件、一次 finish 和一次 DONE，全部核对正文 SHA-256。每轮两个插件各使用主凭证 15 次，随后经实际 ComboboxSelected 事件和 Button.invoke 切换账号，独立 API 与真实 Bun 请求验证新的凭证，并核对磁盘选择及上一代备份。每轮两次预热、30 次负载和一次切号后请求的 33 次上传均正常结束。窗口在负载前、负载后和切号后均由 Aqua 状态和独立 CoreGraphics 查询验证可见。没有声称使用物理鼠标输入。账号目录在测试结束后删除，原始报告保留实际执行过的磁盘断言。

逐样本重新核对了总和、三个角色、稳定 PID 和出生时间；采样器还在读取前后核对完整子树，验证实际 Bun 文件身份和已审查的 Framework UI 映像。约 100 ms 的顺序采样包含调度间隙，记录的是采样峰值。四套既有传输、Chat 和账号结果使用同一个测量网关和 Bun；账号锁辅助程序使用对应源码另行编译。

**原始 `cpu_seconds` 及标为 `*_time_ns` 的 CPU 值不可用于结论。** 此版本把 Mach CPU 计数直接当作纳秒，且没有归档本机 timebase。原始样本未改写；内存字节、进程出生身份和请求延迟不受这个单位错误影响。后续夹具必须保存 Mach timebase，并通过受控 CPU 忙循环与 `process_time_ns`、`getrusage` 的秒数交叉验证后才报告 CPU 秒。

这是首次有效的 macOS 原生名单窗口三轮资源报告。此前两次运行因 Framework CLI 到 Aqua runtime 的映像交接被严格身份检查拒绝，没有有效内存总数。[夹具与重现方式](../../../../build/lite/experiments/rust-macos-native30/README.md)
