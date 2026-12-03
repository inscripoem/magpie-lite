# 真实 Bun 插件的 Chat 契约对照

在 Lite `a18a51d00` 上使用 Linux amd64 和同一个 Bun 1.4.2。两个夹具供应商走各自真实的 Magpie 插件加载和 `fetch` 回调，供应商服务、账号和请求全部在本地隔离。Go 对照使用完整 `serve` 与原 framed 传输。Rust 使用两侧源摘要锁定的 graceful socket 宿主。18 个请求用于成功 SSE 响应头对照，8 个请求用于非流式 Chat。此批是功能差分，记录范围与 [30 并发资源测量](../README.md) 独立。[复现](../../../../../build/lite/experiments/rust-chat-contract/README.md)

## 成功 SSE 响应头

原 Go、冻结 Rust 和头候选各执行六个请求。两个供应商的 201 与 200 SSE 都保留 `Content-Type`，候选额外与 Go 对齐 `Request-Id`、`X-Request-Id`、`Cache-Control: no-cache` 和 `X-Accel-Buffering: no`。供应商的 cookie、自定义头和限流计数仍不出现在公开响应里。六个用例中，候选与冻结 Rust 的状态、正文摘要、正文内容和供应商调用记录一致。补丁不增加 SSE 正文缓存。

实测发现原 Go 在 SSE 正文返回请求的公开模型名，Rust 仍返回供应商模型名。供应商 422 两侧状态相同，错误说明、`Retry-After` 及请求 ID 仍有差异。当时冻结 Rust 对未指定 `stream` 或 `stream:false` 的请求直接返回 400，原 Go 会先向插件请求 SSE，再聚合成 JSON。[头修正前后完整差分](headers-differential.json)

## 非流式 Chat Completions

将非流式请求发送给两个真实插件时，Rust 与 Go 都在上游使用 `stream:true`、`stream_options.include_usage:true`、相同请求模型名及 `Accept`。客户端省略 `stream` 的用例和显式传 `false` 的用例均返回 200。所测响应头与 Go 相同。成功正文除各进程生成的 `created` 时间外逐字段相同，覆盖多语言内容、reasoning、跨帧工具参数、`tool_calls` 与 `length` 结束原因，以及缓存和推理用量。两次 Rust 调用的内部 socket 上传都正常结束。

Rust 的四条异常夹具各只触发一次真实插件请求。实际连接截断、SSE 错误、畸形 SSE JSON 和供应商忽略 `stream:true` 均返回只含 API 错误的 502。传输截断确认了 `opened → source-cut`，已收集的多语言正文没有进入公开响应。此处检验的是候选的失败边界，两条正常用例用于 Go 字段差分。[非流式完整差分](unary-differential.json)

聚合使用一个未完成事件与有界结果，夹具选择一条标准 Chat choice。当前的实现范围包括这些文本、标准工具调用和用量字段。多 choice、供应商专属字段和错误路由、生产流策略与跨平台资源仍需独立验收。

## 样本摘要

- Go 1.26.8 `serve` SHA-256 `a3a538859d23e9a74565b0722adf1808c5da24908e0dc24c84d182178317e1fa`。Bun 1.4.2 SHA-256 `a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c`。
- 冻结 graceful Rust SHA-256 `a1d282e3ceef166fae474f53104e2ddab8f819591e83135f9a08b654f0291818`。头修正候选 SHA-256 `1436f4092b80e4b11d56a973a6dbd43d8edb3d4af514ade238e8c036842c8a38`。[头修正源摘要](headers-source-sha256.json)
- 非流式候选 SHA-256 `03dab997c50c5dd5448df9c458e35d1e94fd7fb43e2b6f035a10a2b419bb14eb`。Rust 候选均使用 `rustc 1.100.1`、系统 `libjson-c.so.5` 和同一 Bun graceful 宿主脚本。[非流式源摘要](unary-source-sha256.json)
