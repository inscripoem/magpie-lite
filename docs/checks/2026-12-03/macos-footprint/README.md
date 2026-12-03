# macOS 内存归属探针

两轮测试均在普通 UID 501 的 arm64 GitHub runner 上启动真实 AppKit 与 WKWebView。系统为 macOS 26.7.2（25G332），SDK 26.5。第二轮记录 Apple clang 21.0.0（`clang-2100.1.1.101`）。两轮均读取了五个已确认夹具进程的物理内存计费，包括两个 WebContent、共享网络进程、共享 GPU 进程及夹具应用。四个 WebKit 进程的 PPID 都是 1，按应用的父子进程树会漏掉它们。

| 运行 | 可读夹具进程 | 每种联盟的未归属成员 | 记录 |
| --- | ---: | ---: | --- |
| `47016820213` | 5/5 | 6 | [原始观察](probe-47016820213.json) · [CI](https://github.com/inscripoem/magpie-lite/actions/runs/47016820213) |
| `47017399897` | 5/5 | 6 | [原始观察](probe-47017399897.json) · [CI](https://github.com/inscripoem/magpie-lite/actions/runs/47017399897) |

第二轮从 WebKit 自身登记表确认了同样的 PID 集合，没有增加可归属成员。两轮的资源与 jetsam 联盟均无漏掉的已知成员或被拒绝的成员查询。探针拒绝汇总两轮的联盟内存，报告中没有整应用总量。可用同一接口测量实际 Go、Bun 和已知 WebKit 进程的计费，结果需标出覆盖范围，并与 Linux PSS 分开。

原始 JSON 仅含合成夹具的进程 ID、角色、计费、UID、联盟字段及系统版本。来源 ZIP 的 SHA-256 分别为 `9eb05909d77462e132ba11ebd97d74d72a69b3f5296e1a00c9c4afc2ab0bbea5` 和 `ae2555e0755448ef5db685456bd8f6435d799b7b5c26a9c289d80d735138ea60`。 [首轮归档](https://github.com/inscripoem/magpie-lite/actions/runs/47016820213/artifacts/15678215031) · [第二轮归档](https://github.com/inscripoem/magpie-lite/actions/runs/47017399897/artifacts/15678331412)

## 原生应用对照

运行 `47018645920` 使用原版 `f2bc05426` 和 Lite `f1b49ef2b`，构建带同等诊断的原生应用并通过 `app providers` 打开设置窗口。普通 UID 501 的 arm64 macOS 26.7.2 runner 使用 Go 1.26.8、Bun 1.4.2 和 SDK 26.5。每档并发各运行一组，70 条请求均通过 4 MiB 内容摘要与 SSE 终止标记校验。两种 provider 均参与，每种实际使用一个合成账号，夹具共配置四个账号。[CI](https://github.com/inscripoem/magpie-lite/actions/runs/47018645920)

物理内存计费只覆盖确认归属的 Go、Bun 和 WebKit 进程，样本内按进程求和。数值单位为 MiB。

| 并发 | 空闲中位数（原版 → Lite） | 负载中位数（原版 → Lite） | 负载峰值（原版 → Lite） |
| ---: | ---: | ---: | ---: |
| 5 | 183.3 → 181.0 | 220.1 → 209.2 | 230.2 → 219.0 |
| 30 | 186.1 → 178.3 | 294.0 → 281.2 | 327.3 → 341.6 |

30 并发的两次峰值样本中，Bun 从 124.2 增至 140.5 MiB，Go 从 108.7 增至 109.0 MiB，WebContent 从 83.1 降至 81.1 MiB。这组样本的峰值增加主要来自 Bun。每个样本均覆盖 Go、Bun、WebContent 和 WebKit 网络进程，少数样本未观测到 GPU 进程。可执行文件体积从 100,228,610 降至 96,892,786 字节，降幅 3.33%。本次结果只覆盖这两个提交和这组归属进程。峰值差异的稳定性需要重复负载才能判断。[核验数据](app-47018645920.json) · [含原始样本的归档](https://github.com/inscripoem/magpie-lite/actions/runs/47018645920/artifacts/15676414324)
