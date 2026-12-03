# macOS 原生 Providers 窗口的 30 并发采样

这个独立夹具运行已通过三平台 Chat、账号持久化和传输验收的 Rust 组合、Bun 1.4.2，以及原仓库的 Python/Tk Providers 窗口。布局和 API 工作由原 `ProvidersWindow` 类提供。独立窗口进程必须使用 Aqua，并在实际 ComboboxSelected 事件和 Button.invoke 回调中完成选择。另一个 CoreGraphics 小程序在负载前、负载后和切换后按 PID 验证一个可见的原生窗口。

每轮运行两个完整预热流，再同时发出 30 个约 4 MiB 请求，两份真实仓库插件各处理 15 个。客户端每读 16 KiB 暂停 5 ms，核对全部内容 SHA-256、1,024 个内容事件、一次 finish 和一次 DONE。负载结束后，通过窗口切换到二号账号，独立 HTTP 会话和真实 Bun 请求分别验证选择，随后核对磁盘记录和上一代备份。33 次套接字上传均须正常结束。账号文件由已有的 Go 格式合成种子生成。

采样使用原 macOS `Reader` 和 `rusage_info_v0` 结构，通过 `proc_listpids(PROC_PPID_ONLY)` 独立发现 Rust 和窗口的全部后代。每个采样核对根进程出生时间与可执行文件、Bun 文件身份、前后进程集合。其他已归属的后代计入总和。窗口 Python 解释器的开支也计入。指标为每进程的 `ri_phys_footprint` 之和，resident bytes 和 CPU 另列。这个指标与 Linux PSS 各有含义。WindowServer 是系统共享服务，没有列为应用自己的进程。

CPython 3.12.10 的 Aqua 启动会在同一 PID 和出生时间下交接到 Framework 内的 `Python.app`。夹具在窗口启动前独立执行所选 CLI 解释器，以其隔离的 sysconfig 元数据定位这个具体 runtime，再核对已审查的 launcher/runtime SHA 对和本机架构。实际采样继续核对该 runtime 的设备、inode、出生时间和完整子树。最初两轮因尚未识别这项交接而拒绝采样，30 条流通过但资源总数不可用。映像清单保存了第二轮原始产物的摘要和运行链接。[已审查的 Python 映像](python-runtime-images.json)

这份首次原生预算采用完整目录。它记录当前 100,000,000 字节参考线的中位和最高比较结果，命令成功表示行为和采样有效。`summary.json` 的数字和比较字段用于判定资源目标。

[首次有效三轮结果](../../../../docs/checks/2026-12-03/rust-macos-native30-stock/README.md)为 117.82、121.15、127.92 MB footprint，尚未达到参考线。这是包含 Python/Tk 的运行时名单夹具，不是完整上游前端。原报告的内存与身份有效，旧 CPU 衍生秒因未换算 Mach timebase 不可用，原始样本保持原样。

当前采样器在应用启动前读取本机 `mach_timebase_info`，运行约 200 ms 的进程 CPU 忙循环，并与 `process_time_ns` 及 `getrusage` 的 CPU 秒交叉核对。只有校验通过才产生 CPU 秒；样本同时保存原始 Mach ticks 和转换后的纳秒，汇总保存比率与验证数据。[固定 XNU 赋值链和头文件来源](cpu-time-sources.json)只是来源证据，不表示 runner 内核与该源码版本相同。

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

`source-inputs.json` 锁定被复用的仓库辅助代码和已经验收的组合源码清单。在[手动工作流](../../../../.github/workflows/lite-rust-platform-fixture.yml)设置 `profile=composed` 与 `native_macos_30=true`，该选项只运行 macOS。其余传输、Chat 和账号文件锁检查在同一个候选上先执行。

## 显式目录索引配对

`--catalog-pair` 保留所有原生窗口、完整流、真实 Bun 凭证、账号落盘、备份和 33 次上传检查。它在同一个 macOS 候选上交错运行 raw/indexed 各三轮，使用相同的真实 Bun、适配 host 和启动器，只通过每轮隔离 HOME 中的单一布尔 marker 选择目录读取方式。默认仍执行完整目录的单组测量。工作流还必须显式设置 `native_macos_catalog_pair=true`；报告存入单独目录。

[Mac 输入摘要](index-pins.json)固定已实际观察到的 arm64 Bun 映像、原始 host、适配 host、完整目录、manifest 及所有生成器源码。索引复用[现有 Bun 实现](../bun-catalog-index/README.md)：准备过程在应用启动和资源采样之外，验证所有提供商值与原生 JSON 解析相同，随后用实际 Mac Bun 执行生命周期检查。这个 Bun 目录快照及字节范围格式与 Go 的冷准备微实验是不同实现。

配对的每个采样仍按真实 Bun 可执行文件认定归属。索引接受原始日志必须与整轮全部采样识别出的唯一 Bun PID 相符，raw 不得接受索引，indexed 必须恰好接受一次完全匹配的目录及 326 条提供商记录。所有生成输入每轮启动前重新核对摘要。配对汇总为两组分别保存峰值、中位、延迟和参考线结果，原始接受日志保留在适配器目录。[实际 Mac 配对](../../../../docs/checks/2026-12-03/rust-macos-native30-catalog-pair/README.md)的六轮均通过功能与 CPU 时钟校验，峰值中位从 125.65 降至 124.15 MB；采样有较大间隙，完整前端仍待测。

`python3 -B "$native/check_guards.py"` 可在不启动应用、不生成目录的情况下检查错误 Bun/host/目录/源码、错误或重复接受记录、跨轮 PID、marker 范围和 CPU 单位错误的拒绝分支。该检查也在原生预算工作流中运行。
