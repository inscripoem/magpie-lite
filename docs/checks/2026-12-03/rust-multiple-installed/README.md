# 两个上游插件的实际宿主差分

固定上游 B6 的 FakeCo 与 RenewCo 原始模块，现在可以在受限 Rust 实验中由同一个实际 Bun 宿主加载，并用四个原版账号处理请求。默认产品仍用 Go；此证据不代表完整插件生态、迁移或整机资源验收。

本次候选 SHA256 为 `3a09ef59312a71529033a72437b2a429bb853baf780b1a4f61d3e870910817ff`，1,546,712 字节。基线是 Unicode 修正的 `b77e9909…` 及其已测生成源。新的覆盖层只修改 provider 目录和一次 Chat URL 选择调用，增加原样 B6 Renew 模块。未更改历史实验、默认源码或原始记录。[实验源码和重现命令](../../../../build/lite/experiments/rust-multiple-installed/README.md)

## 已完成的功能

| 对照 | 结果 | 实际 Bun PID | 模型 / 账号 | 完整厂商 SSE / 拒绝 |
| --- | --- | --- | --- | --- |
| 原版 B6 Go + 原分帧宿主 | 通过 | 371401 | 5 / 4 | 13 / 2 |
| 新 Rust + 原分帧宿主 | 完整差分通过 | 371896 | 5 / 4 | 13 / 2 |
| 同一新 Rust + 半关闭套接字宿主 | 完整差分通过 | 372068 | 5 / 4 | 13 / 2 |
| 同一新 Rust + 套接字独立复核 | 完整差分通过 | 376979 | 5 / 4 | 13 / 2 |

每一行的两个 installed spec 和四个账号都属于同一个 Bun PID。日志记录实际 `init`、`providers`、`load`、`fetch` 和通知。FakeCo 和 RenewCo 的每个账号都调用了真实 `load`，所有厂商请求到同一隔离环回端点，账号的 Authorization 和模型 ID 逐项核对。这里使用两个不同的上游测试模块；它们都是 OpenCode 形态，没有覆盖 Pi。

原版 Go 写出的四行 `logins.json` 原字节输入 Rust。公开 ID 与完整 pin 没有替换或重新命名：

| 提供商 / 账号 | Go 与 Rust 实际公开 pin |
| --- | --- |
| FakeCo / API key | `fakeco/ba71bd75de23fa0b` |
| FakeCo / API key (2) | `fakeco/f44cc4810d7216af` |
| RenewCo / one@renew | `renewco/7b6260487de5aac1` |
| RenewCo / two@renew | `renewco/5f23f6b8d9874815` |

四个账号都分别用完整 pin 和裸 ID 发请求。两个跨 provider pin 请求被拒绝，并且没有触达厂商。FakeCo 刷新模型之后，RenewCo 目录和请求继续有效；新模型别名仍转换成原版厂商 `fake-1`。公开响应的目录信封、原始顺序、模型/账号全部字段、`created`、错误正文及完整解析后的 SSE 与 Go 比较。只替换独立运行的环回厂商端口。

RenewCo 声明的模型 URL 是 `https://renew.invalid/v1`。实际 `auth.loader` 才给出环回 `/v1`；新覆盖层使用真实 `load` 返回值，没有伪造 options 或改写上游 JS。外部原子替换使 `renewco#2` token 过期后，实际 `auth.refresh` 消耗 `r-ok-two` 一次，把 `access=a-1`、`refresh=r-ok-two+` 及一小时后的到期时间写入磁盘。厂商随后看到新 access，下一条请求复用它，另一个 Renew 账号仍使用自己的凭证。保存和 renewed 通知也来自同一 Bun。所有值均为此夹具的合成凭证。

到期时间按实际执行时的有效窗口验证，Go/Rust 的墙上时间可以不同；其余持久化 token/账号字段精确比较。没有断言后台 keepalive 或过期并发请求的调度已经兼容。

## 保留的 red 与以前的盲区

[未改 B77](b77-red/result.json) 在相同四行 Go 登录文件下真实退出，原因是 `expected one preinstalled package fixture`，没有发出厂商请求。这是扩展前的功能 red。

[初版覆盖层](envelope-red/result.json) 已跑通两个模块与请求，但完整模型响应差分因缺少 `first_id`、`last_id`、`has_more` 而失败。这是继承自 B77 的实际兼容缺口。[旧单插件工具](../../../../build/lite/experiments/rust-installed-provider/provider_differential.py)只投影 `object/data`、排序列表并忽略 `created`，所以不能据旧结果声称模型信封完全兼容。

修复依据固定 Go `listModels`：`has_more=false` 始终存在；非空时边界来自目录实际首尾；空列表省略两个边界字段。`listModels` 自身不按 ID 排序，目录有其 provider/模型来源顺序，用户设置可再改变顺序。首版排序后的对照工具也已改为保留原始顺序。当前 7 个单元测试通过，包括空目录边界及目录顺序规则；实际双插件空目录没有做运行验证。[源码匹配点](upstream-source-audit.json)

## 来源和独立核验

- 上游：`b6c843dbad7029f16d0d74a994b7c490b2299e10`。
- Go：`362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1`。
- Bun 1.4.2：`a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c`。
- FakeCo 原始模块：42,413B，`0b8f0cb85b2f512da255797f02a0fb64a06fe839920e157120c083fa4b7a9d55`。
- RenewCo 原始模块：2,178B，`6bff446afea6d96c26a963d4fe2c1cbbfbca6d93559e58b750f0c2970633a893`。

[构建记录](build.json)、[21 份生成源摘要](compiled-sources.json)及[工具/外部输入锁](source-lock.json)分别保存。B77 main 继承的非 installed 旧分支还有四份 repo `include_bytes`，原来的生成源清单未覆盖它们；本次额外锁定了实际输入。未使用的旧分支 Fake 模块是当前仓库 `24380e0…`；本次实际 installed Fake 模块始终是上方 B6 `0b8f0cb…`。这项边界没有通过隐藏输入或复用旧 binary 摘要掩盖。

独立 `verify.py` 不复用合同工具的比较函数，重新比较完整 JSON、原始 ID/pin、持久化 token 字段和实际 Bun RPC，并核对源码与 binary。全部运行发起的实际 Bun PID 均已退出。[独立结果](verified.json) · [进程清理](cleanup.json) · [完整摘要](SHA256SUMS)

工具开发中曾把 Go 的 API 标签、厂商别名和模型刷新前后列表写成错误预期，及首次 red 使用了错误 HOME 前缀；这些失败尝试均保留在 [harness-development](harness-development)。它们不是产品失败，也未当作 red 证据。

## 尚未证明

当前只接受两份已锁模块与四个指定账号槽位。裸 `/v1/models` 之外的查询路由、`kind`/`format`、ETag/wait、模型曝光上限与用户排序没有实现；B6 本身也没有通过 `limit`/`after`/`before` 将这个接口分页。OAuth 登录、后台 keepalive、续期被拒绝后的 lapsed 状态、完整错误/失败回退语义、并发续期、多进程迁移、其他社区插件和 Pi 尚未验收。

覆盖层目前逐请求调用真实 `load`；Go 会在 sign-in 未变化时缓存 options。两者本次公开请求与状态结果相同，但额外控制 RPC 的成本及正确失效的缓存尚未验收。

基于固定 B6 源码，还有一项尚未动态验证的时序风险：Go 缓存命中会先取旧 options 的 `baseURL` 形成请求 URL，Bun `fetchAs` 随后才刷新/重建 loader，并保留该 URL；当前 Rust 的逐请求 `load` 可能先完成刷新再形成 URL。若续期也改变 loader 的 `baseURL`，首条请求的路由可能与 Go 不同。这次原样 RenewCo 的 baseURL 恒定，现有完整差分不覆盖此情形，不能据此声称完整等价。[规则与下一阶段方案](../../../../build/lite/experiments/rust-loader-cache/README.md)

后续[独立拒绝实验](../rust-loader-cache-refusal/README.md)已在未改 `3a09` 和完全原样 Renew 上确认两个真实 red：被拒绝的登录没有 Go 的持久化 `lapsed` 标记，401 的错误消息也缺 Go 的提供商/HTTP/code 修饰。本页的成功路径证据保持原样，不能用来覆盖这些失败路径缺口。

初次 socket 功能运行与主任务的 Go race 有时间重叠，只作为完整请求/状态的功能证据。后来在明确释放的小功能 slot 中，用同一 binary/源码/原始 Go 登录文件和参数顺序完成了一次[独立 socket 复核](socket-isolated/result.json)，同样通过且实际 Bun PID 已退出。这里没有性能或时序断言，也没有资源采样。此候选的内存、CPU、启动和 30 并发均未测；不能沿用 B77 的旧性能结果。macOS、Windows 和可见界面也未测。
