# Rust 插件宿主的跨平台验证

这个夹具把原有 Rust/Bun 套接字和 Providers API 候选放到 Linux、macOS 和 Windows 的原生进程上验证。每侧使用 Bun 1.4.2、相同的两个测试插件和四个合成账号。完整的 SSE 事件在截断时保留、取消到达供应商夹具，后续两个 4 MiB 响应通过校验。两个独立会话验证 UTF-8 账号标签和选择切换，Bun 的实际请求证明所选凭证已生效。父进程的输入管道关闭后，测试等待 Rust 与 Bun 退出并记录结果。

在 `Lite Rust native platform fixture` 手动工作流运行。它从仓库锁定的 Rust 源组装 Go 插件宿主适配，校验 json-c 0.18 源归档的 SHA-256，再静态编译这份 JSON 库。每个平台分别验证原分帧与套接字传输。产物包含工具链、绑定源码摘要、真实应用日志和行为结果。该工作流覆盖无界面的原生进程和隔离的本地插件夹具。同负载资源和实际原生窗口分别验收。[工作流](../../../../.github/workflows/lite-rust-platform-fixture.yml)

`c752991f3` 的 Linux x86_64、macOS arm64、Windows x64 三个平台共六个传输用例全部通过。候选明确将已接受的公共连接和 Bun 上传连接设为阻塞模式，避免监听套接字的非阻塞标记影响读写。报告保存工具链、三个产物摘要及之前的失败记录。[产物核验](../../../../docs/checks/2026-12-03/rust-platform-47042817335.json) · [实际运行](https://github.com/inscripoem/magpie-lite/actions/runs/47042817335)
