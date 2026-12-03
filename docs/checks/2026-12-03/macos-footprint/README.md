# macOS 内存归属探针

两轮测试均在普通 UID 501 的 arm64 GitHub runner 上启动真实 AppKit 与 WKWebView。系统为 macOS 26.7.2（25G332），SDK 26.5。第二轮记录 Apple clang 21.0.0（`clang-2100.1.1.101`）。两轮均读取了五个已确认夹具进程的物理内存计费，包括两个 WebContent、共享网络进程、共享 GPU 进程及夹具应用。四个 WebKit 进程的 PPID 都是 1，按应用的父子进程树会漏掉它们。

| 运行 | 可读夹具进程 | 每种联盟的未归属成员 | 记录 |
| --- | ---: | ---: | --- |
| `47016820213` | 5/5 | 6 | [原始观察](probe-47016820213.json) · [CI](https://github.com/inscripoem/magpie-lite/actions/runs/47016820213) |
| `47017399897` | 5/5 | 6 | [原始观察](probe-47017399897.json) · [CI](https://github.com/inscripoem/magpie-lite/actions/runs/47017399897) |

第二轮从 WebKit 自身登记表确认了同样的 PID 集合，没有增加可归属成员。两轮的资源与 jetsam 联盟均无漏掉的已知成员或被拒绝的成员查询。探针拒绝汇总两轮的联盟内存，报告中没有整应用总量。可用同一接口测量实际 Go、Bun 和已知 WebKit 进程的计费，结果需标出覆盖范围，并与 Linux PSS 分开。

原始 JSON 仅含合成夹具的进程 ID、角色、计费、UID、联盟字段及系统版本。来源 ZIP 的 SHA-256 分别为 `9eb05909d77462e132ba11ebd97d74d72a69b3f5296e1a00c9c4afc2ab0bbea5` 和 `ae2555e0755448ef5db685456bd8f6435d799b7b5c26a9c289d80d735138ea60`。 [首轮归档](https://github.com/inscripoem/magpie-lite/actions/runs/47016820213/artifacts/15678215031) · [第二轮归档](https://github.com/inscripoem/magpie-lite/actions/runs/47017399897/artifacts/15678331412)
