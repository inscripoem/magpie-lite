# macOS 原生 Providers 窗口的 30 并发采样

这个独立夹具运行已通过三平台 Chat、账号持久化和传输验收的 Rust 组合、Bun 1.4.2，以及原仓库的 Python/Tk Providers 窗口。布局和 API 工作由原 `ProvidersWindow` 类提供。独立窗口进程必须使用 Aqua，并在实际 ComboboxSelected 事件和 Button.invoke 回调中完成选择。另一个 CoreGraphics 小程序在负载前、负载后和切换后按 PID 验证一个可见的原生窗口。

每轮运行两个完整预热流，再同时发出 30 个约 4 MiB 请求，两份真实仓库插件各处理 15 个。客户端每读 16 KiB 暂停 5 ms，核对全部内容 SHA-256、1,024 个内容事件、一次 finish 和一次 DONE。负载结束后，通过窗口切换到二号账号，独立 HTTP 会话和真实 Bun 请求分别验证选择，随后核对磁盘记录和上一代备份。33 次套接字上传均须正常结束。账号文件由已有的 Go 格式合成种子生成。

采样使用原 macOS `Reader` 和 `rusage_info_v0` 结构，通过 `proc_listpids(PROC_PPID_ONLY)` 独立发现 Rust 和窗口的全部后代。每个采样核对根进程出生时间与可执行文件、Bun 文件身份、前后进程集合。其他已归属的后代计入总和。窗口 Python 解释器的开支也计入。指标为每进程的 `ri_phys_footprint` 之和，resident bytes 和 CPU 另列。这个指标与 Linux PSS 各有含义。WindowServer 是系统共享服务，没有列为应用自己的进程。

CPython 3.12.10 的 Aqua 启动会在同一 PID 和出生时间下交接到 Framework 内的 `Python.app`。夹具在窗口启动前独立执行所选 CLI 解释器，以其隔离的 sysconfig 元数据定位这个具体 runtime，再核对已审查的 launcher/runtime SHA 对和本机架构。实际采样继续核对该 runtime 的设备、inode、出生时间和完整子树。最初两轮因尚未识别这项交接而拒绝采样，30 条流通过但资源总数不可用。映像清单保存了第二轮原始产物的摘要和运行链接。[已审查的 Python 映像](python-runtime-images.json)

这份首次原生预算采用完整目录。它记录当前 100,000,000 字节参考线的中位和最高比较结果，命令成功表示行为和采样有效。`summary.json` 的数字和比较字段用于判定资源目标。

运行前按[组合与编译说明](../rust-portable-combined/README.md)创建可移植组合，并用 macOS 静态 json-c 的既有 CI 参数编译。`gateway_source` 指向带 `source-hashes.json` 的生成目录。`binary` 必须来自该构建。UI 使用的 Python 必须带 Aqua Tk 和可见的登录桌面。

```sh
repo=$(git rev-parse --show-toplevel)
native="$repo/build/lite/experiments/rust-macos-native30"
gateway_source=/absolute/generated/compound
binary=/absolute/compiled/magpie-rust
bun=/absolute/bun-1.4.2
catalog=/absolute/catalog.json
binary_sha=$(shasum -a 256 "$binary" | awk '{print $1}')
bun_sha=$(shasum -a 256 "$bun" | awk '{print $1}')
python3 "$native/run.py" --repo "$repo" --gateway-source "$gateway_source" \
  --binary "$binary" --binary-sha256 "$binary_sha" --bun "$bun" --bun-sha256 "$bun_sha" \
  --catalog "$catalog" --trials 3 --out /absolute/new-report
```

`source-inputs.json` 锁定被复用的仓库辅助代码和已经验收的组合源码清单。准备的输入校验与 Python AST、CLI 参数和 Linux 平台拒绝检查已通过。本机没有执行 macOS 桌面、CoreGraphics 或 libproc，实际 30 并发数字待原生 runner 产出。在[手动工作流](../../../../.github/workflows/lite-rust-platform-fixture.yml)设置 `profile=composed` 与 `native_macos_30=true`，该选项只运行 macOS。其余传输、Chat 和账号文件锁检查在同一个候选上先执行。首次实际 macOS 窗口和预算结果待原生报告产出。
