# 可见窗口下的百兆原型

同一 Linux 负载已在加入账号持久化和 Chat 差分修正的 Rust 候选上复测。开启持久化时，三轮整树峰值 PSS 中位数为 99.38 MiB（104.21 MB）。[新版成对实测](persistence-paired/README.md)

Linux amd64 上，Rust 网关、Bun 1.4.2 和 C/Tk Providers 窗口同时运行。两组使用相同的网关二进制、插件宿主、Bun、窗口和目录。每组跑三轮 30 并发，每请求约 4 MiB SSE，每读 16 KiB 暂停 5 ms。两份真实夹具插件各处理一半请求。两组分别运行原整份 JSON 解析和按提供商读取。[可复建源码](../../../../build/lite/experiments/rust-native-roster/README.md) · [逐轮数据](catalog-paired-shortspan/summary.json) · [核验记录](catalog-paired-shortspan-verified.json)

| Linux 可见窗口 | 三轮应用峰值 PSS | 峰值中位数 | 负载 CPU 中位数 | 完成 P95 |
| --- | --- | ---: | ---: | ---: |
| 原目录读取 | 121.08、112.48、127.39 MiB | 121.08 MiB | 1.46 秒 | 3,261 ms |
| 按提供商读取 | 111.56、96.73、96.11 MiB | **96.73 MiB** | 1.04 秒 | 3,090 ms |

96.73 MiB 约为 101.43 MB，索引组最高一轮约 117.0 MB。索引组中位峰值样本包括 Rust 2.79 MiB、Bun 78.24 MiB、窗口 15.70 MiB。六个峰值应用样本的进程读取跨度为 2.12–5.47 ms。Xvfb 是单列的测试显示服务器。[索引启用记录](catalog-index-acceptance.jsonl)

180 条负载响应、12 条预热和 6 条切换后的探针流全部通过正文和结束事件校验。每轮负载两家提供商各走主账号 15 次。用原生控件切换后，独立会话回读成功，供应商夹具确认紧接的真实 Bun 请求使用新账号。每个索引组 Bun PID 都确认启用索引，完整原目录的 326 项数据逐一通过生成期校验。[账号及资源原件](catalog-paired-shortspan/) · [目录生命周期](../../../../build/lite/experiments/bun-catalog-index/README.md)

首次三个配对的峰值中位从 110.81 降至 99.78 MiB，部分样本读取跨度接近一秒。上表采用重新采集的短跨度配对。窗口已接到真实插件列表与会话账号，完整编辑器、持久化、同步及三平台的原生预算仍需验证。[首次配对](catalog-paired-verified.json) · [无目录适配的可见窗口测量](control-only/summary.json)
