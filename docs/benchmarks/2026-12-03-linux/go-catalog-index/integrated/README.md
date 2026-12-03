# Go 与 Bun 模型目录索引集成对照

在 Linux amd64 上，用同一个 Go 1.26.8 无界面网关与官方 Bun 1.4.2 完成三组成对的 30 并发请求。两组每轮都从 tmpfs 上的全新配置和缓存启动，使用两种环回插件和四个合成账号。两插件各处理 15 条约 4 MiB 的 SSE 流，每读 16 KiB 暂停 5 ms。180 条负载响应均通过正文和结束事件校验，另有 4 条预检响应通过。[复现](../../../../../build/lite/experiments/go-bun-catalog-index/README.md) · [负载原始输出](paired/summary.json) · [预检原始输出](smoke/summary.json)

| 指标 | 常规目录 | 启用目录索引 |
| --- | ---: | ---: |
| 三轮负载峰值 PSS | 390.07、400.08、416.97 MiB | 351.34、371.97、361.43 MiB |
| 负载峰值 PSS 中位数 | 400.08 MiB | 361.43 MiB |
| 空闲 PSS 中位数 | 168.08 MiB | 156.31 MiB |
| 启动阶段采样峰值 PSS 中位数 | 155.28 MiB | 123.36 MiB |
| 插件就绪时间中位数 | 576 ms | 454 ms |
| 负载首字节 P95 | 1,633 ms | 1,999 ms |
| 负载完成 P95 | 5,062 ms | 4,730 ms |

峰值 PSS 中位数降低 9.7%，首字节 P95 在本次对照中增加 366 ms。P95 取每组 90 个请求。PSS 计入 Go 网关和 Bun 的 Linux 进程树。此负载覆盖无窗 CLI 和合成环回插件。[汇总及原始文件 SHA-256](verified-summary.json)

索引组通过 `MAGPIE_LITE_CATALOG_INDEXED=1` 启用派生缓存。每轮都确认 Go 网关 PID 实际发布索引，同一轮被采样的 Bun PID 接受了匹配原目录 SHA-256 的 326 项索引。首次发布耗时分别为 36.9、39.1 和 205.9 ms，Bun 验证并接受索引耗时分别为 11.6、11.5 和 26.2 ms。快照占 6,716,902 字节，其中索引及头部共 16,401 字节。以上写入耗时来自 tmpfs，实际磁盘写入耗时待测。[第一轮迹线](paired/01-indexed-index.jsonl) · [第二轮迹线](paired/02-indexed-index.jsonl) · [第三轮迹线](paired/03-indexed-index.jsonl) · [预检迹线](smoke/01-indexed-index.jsonl)

源版本为 `a18a51d00b859ddc8712ead258d6037205fadf45`。八项 Go 定向检查和 Bun 读取器生命周期检查通过，其中包括 FIFO 截止、旧句柄与损坏快照的路径。此方案保留现有目录和同步格式，当前以显式试验开关启用。[构建及定向检查日志](build.txt) · [原始和生成源码 SHA-256](source-hashes.json)
