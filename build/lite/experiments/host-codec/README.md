# 插件宿主分片接收实验

对照使用当前 Lite 的 `internal/plugin/host.go`。两个候选都借用 stdout 读取缓冲区，在下次读取前把 Base64 解码到队列拥有的 Go 切片。两种候选共用原来的消息分发、队列、额度和取消逻辑。Rust 只接管常见的 Base64 分片，原来的 Go 解码器仍处理其他格式和错误。脚本通过 Go overlay 构建，实验文件不会进入默认产品。实测范围、资源结果与保留默认实现的理由见[对照报告](../../../../docs/benchmarks/2026-12-03-linux/host-codec.md)。

在 Linux amd64 准备 Go 1.26.8、Bun 1.4.2、Rust 1.100.1、C 编译器及 Go 模块缓存。可用 `LITE_PROBE_GO`、`LITE_PROBE_BUN`、`LITE_PROBE_RUSTC` 指定工具。先用对应的 Go 运行 `make -f Makefile.lite lite-assets`。从仓库根运行以下命令，指定新的工作目录保存产物和验证日志。

```sh
work=$(mktemp -d)
bash build/lite/experiments/host-codec/run.sh build "$work"
bash build/lite/experiments/host-codec/run.sh measure "$work"
```

`build` 先检查现有实现超过组件分配预算，再跑候选的字节、取消、慢读及真实 Bun 100 MiB 响应测试，最后生成参数相同的三个 headless 可执行文件。`measure` 使用两个本地插件、5/30 并发和三个交替顺序的试次。测量前会校验三个构建产物和打包资源的摘要。工具校验流内容并将原始指标写入 `process.json`，负载结束后另取 Go profile。运行 `measure` 时应结束其他测试、构建和压测。
