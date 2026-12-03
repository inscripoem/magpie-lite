# B6 已安装插件与原版账号 ID 实测

同一候选已有目录索引复测，30 并发无窗进程峰值 PSS 中位数为 84.73 MB、最高 91.53 MB，原版 pin 和完整功能差分继续通过。[索引后的实测及延迟取舍](indexed/README.md)

Linux amd64 上，纯上游 Go `b6c843db` 与 Rust 候选使用同一 Bun 1.4.2、同一原版 FakeCo 源文件、相同的 exports-only 已安装包和两个合成账号。厂商服务、插件认证与配置均在隔离夹具中。Rust 的原分帧和套接字传输均通过严格差分。[源码与复现](../../../../build/lite/experiments/rust-installed-provider/README.md) · [Go 原始记录](go-result.json) · [Rust 原分帧](rust-framed.json) · [Rust 套接字](rust-socket.json)

冷启动和显式刷新后的公开模型行逐字段相同，账号目录的 `models=full` 也逐字段比较。公开 `fake-after` 送给厂商时使用 `fake-1`，返回的 SSE 保留 `fakeco/fake-after`。同一原版 pin 在 Rust 中继续工作，完整 pin 和裸 ID 都命中所指定的账号。外部原子替换 Go 生成的关闭账号文件后，同一 Rust 进程能读取新状态，显式 pin 仍可调用该已关闭账号。指定不支持模型的账号返回 400，未知账号返回 404，三个错误用例均没有厂商调用。

修复前，Rust 使用磁盘中的 `plugin:fakeco` 记录 ID 作为公开 ID。上游对这种插件使用裸 `fakeco` 的回退 ID。旧版候选在实际网关测试中因原始 ID 不同而失败。修正后，两种传输都使用原版 `ba71bd75de23fa0b` 和 `f44cc4810d7216af`，测试在发送前直接比较原始 ID。归一化报告仅用于其余可变字段。[修复前的失败](red-original-pins.json) · [Go 账号文件](logins.boot.json) · [源码摘要](gateway-source-hashes.json) · [单元测试](unit-tests.json)

| 无窗口入口 | 三轮整树峰值 PSS MiB | 峰值中位数 | 最高峰值 | CPU 中位数 | 首字节 P95 | 完成 P95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 纯上游 Go 与 Bun | 387.74、402.72、371.61 | 387.74 MiB | 402.72 MiB | 19.26 秒 | 2,111 ms | 6,164 ms |
| Rust 与 B6 套接字宿主 | 107.33、100.28、106.78 | 106.78 MiB | 107.33 MiB | 1.59 秒 | 1,460 ms | 3,457 ms |

Rust 中位峰值约 111.96 MB，最高约 112.55 MB。每轮为 30 条同时发起的 4 MiB 文本流，两个原版 pin 各 15 条。每次读 16 KiB 后暂停 5 ms。六轮共 180 条负载流通过文本哈希、全部 SSE 事件、终止标记与厂商凭证核对。Rust 每轮有 30 次实际内部套接字上传，Go 使用原始分帧。两侧模型目录使用整份 JSON 读取。峰值按同一采样时刻的网关和 Bun PSS 相加，延迟取每侧 90 条请求的最近秩 P95。[原始样本及结果](load-paired/summary.json) · [较小响应的准入检查](load-smoke/summary.json)

该 Rust 二进制 SHA-256 为 `9332f2902562391e637b63c0619f01aa5814f7066396d622471fb0b6b0c9a267`。新增五个单元测试后重新编译，运行二进制逐字节相同。Go 对照 SHA-256 为 `362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1`。这批资源数据使用一个已安装插件的无窗口入口，先前双插件加可见窗口的百兆试验有独立的测量记录。[构建和宿主摘要](b6-host-manifest.json) · [存档校验](SHA256SUMS) · [双插件可见窗口试验](../rust-native-roster/persistence-paired/README.md)

已比较的管理员刷新结果包括数量、撤回项、提供商 ID 与模型 ID。完整管理员提供商对象、其他插件与账号类型、用户模型设置和价格、其余网关协议、备份及同步的 Rust 实现仍需验收。
