# Bun 直接写入字节视图对照

Linux amd64 上，同一个 Rust 网关、Bun 1.4.2、索引目录和可见 C/Tk Providers 窗口运行三组交错配对。每轮 30 条并发 SSE，每条约 4 MiB，两个实际夹具各处理 15 条。两侧使用 Go 写入的同一账号状态并验证原生窗口切换后的账号。180 条负载流全部通过正文摘要、事件计数和结束标志校验。试验结果支持继续使用现有 Buffer 路径。[复现](../../../../build/lite/experiments/bun-socket-views/README.md) · [存档校验](SHA256SUMS)

| 上传方式 | 每轮整树峰值 PSS MiB | 中位峰值 MiB | 最高峰值 MiB | Bun 中位 PSS MiB | 采样 CPU 中位秒 | 首字节 P95 ms | 完成 P95 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原 Buffer 路径 | 91.79、115.88、95.44 | 95.44 | 115.88 | 76.13 | 1.27 | 1,501 | 3,081 |
| 直接传入字节视图 | 114.21、125.27、130.96 | 125.27 | 130.96 | 105.92 | 1.39 | 1,565 | 3,138 |

Bun 字段取各轮整树峰值采样内的分进程 PSS。同期 Rust 和 Tk 中位值分别为 3.56→3.62 和 15.75→15.73 MiB。Bun 空闲 PSS 各轮约 49.58–52.71 MiB，峰值差集中在负载期间。P95 使用各侧 90 条请求的最近秩。Xvfb 单独采样。[核验及各进程峰值](verified.json) · [逐轮进程采样与请求](paired/)

该候选通过 Bun 的同步 `Socket.write(view, offset, byteLength)` 借用原有字节，省去宿主的 `chunk.buffer` 访问和每次重试构造的视图。WebKit 对不超过 1,000 元素的 `FastTypedArray` 在物化时复制，对较大的 `OversizeTypedArray` 转交现有 backing，同时再次报告分配费用。原写法因此可能更早触发 GC。这一因果仍需带运行时计数的独立采样确认。[Bun 同步绑定](https://github.com/oven-sh/bun/blob/744846f84/src/jsc/bindings/bindings.cpp#L3490-L3519) · [WebKit 阈值](https://github.com/oven-sh/WebKit/blob/2e2aa2290fac856d6f451ceacb58f7f5b44dd057/Source/JavaScriptCore/runtime/JSArrayBufferView.h#L192) · [WebKit backing 转移](https://github.com/oven-sh/WebKit/blob/2e2aa2290fac856d6f451ceacb58f7f5b44dd057/Source/JavaScriptCore/runtime/JSArrayBufferView.cpp#L271-L333) · [GC 分配计数](https://github.com/oven-sh/WebKit/blob/2e2aa2290fac856d6f451ceacb58f7f5b44dd057/Source/JavaScriptCore/heap/Heap.cpp#L775-L781)
