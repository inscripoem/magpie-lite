# 独立 macOS 进程树采样器原型

这是一个有限的测量工具实验，尚未在 macOS 构建或执行。当前 Linux 环境没有 macOS SDK。它没有接入正式采样器、应用或 CI，也没有产生新的内存、CPU 或性能结果。

## 现有数据中的问题

[既有原生配对](https://github.com/inscripoem/magpie-lite/actions/runs/47072185189)使用同一 Python 控制器中的线程采样，目标等待为 100 ms。原始六轮的全部采样间隔中位数为 172.90–222.04 ms，最大为 603.27 ms。空闲与负载的间隔接近，单次进程读取通常只有数毫秒。GIL 竞争是尚待检验的假设，现有记录不能单独证明原因。

[离线复算](previous-gaps.json)包含各轮完整/分阶段间隔和输入 SHA-256。[audit_previous.py](audit_previous.py)只读取固定运行及其已完成的独立核验，没有重跑负载。

```sh
python3 -B audit_previous.py /absolute/extracted-run-47072185189 /absolute/new-gaps.json
```

## 有限方案

[sampler.c](sampler.c)是独立普通优先级进程，使用 `mach_wait_until` 等待固定绝对时限。它读取本机 Mach timebase，不硬编码 125/3，不修改调度优先级。它直接写独占创建、权限 0600 的 JSONL 文件，周期数据不经 Python 管道。stdin/stdout 只用于三次带序号的时钟往返、启动和停止。

每个有效样本保留如下条件。

- 两个根来自控制器已启动且仍存活的子进程，预期 PID、出生时间及可执行文件由调用方提供。两根必须仍是该控制器的直接孩子，普通用户和 image 的 canonical path、device、inode 必须符合声明。
- `PROC_PPID_ONLY` 枚举两棵完整子树，每棵最多 64 个进程。可能截断、重复、环、跨根重叠、未知身份或读取失败使运行失败，不能当作零占用。所有额外后代都计入，Bun image 必须在 Rust 树中恰好出现一次。
- 每个 PID 读取前后核对出生时间及 image，跨样本保留 PID 的出生/image 身份。读取后再次枚举两棵带父子边的树并严格比较。原始父子边写入报告，离线校验会重新追溯每个后代所属的根。
- 保存 discovery/read/recheck 窗口对应的 Mach 时刻、原始 CPU Mach 计数、footprint 与 resident。保留实际间隔、原请求时限和遗漏的周期数。每个时间窗口仍是顺序读取，不能当作同时原子快照。
- helper 和 controller 不进入应用总和。helper 自身的采样 footprint/resident，以及从进程启动到写 footer 前的 `getrusage` CPU 秒另列，以便评估测量开支。最终 footer/关闭文件的少量 CPU 未计入该截点。

输出必须有完整 header、连续样本和 completion footer。任何遗漏序号、归属未知、错误合计、时钟不一致或错过请求时限，Python 校验都拒绝生成可信资源汇总。失败时保留原始文件作诊断，不改采样周期以掩盖遗漏。即使全部时限达到，结果也只代表采样峰值，无法证明两个样本之间没有更短的尖峰。

固定参考中的 `proc_listpids` 会把底层 `-1` 返回值转换为零并保留 errno。C 观察器在枚举前清 errno，零结果伴随错误时拒绝样本，不将其解释为空列表。[实现来源](header-references.json)

## 构建与调用

仅在普通用户的原生 macOS 上构建。原生验收须记录检出提交、C 源摘要、完整编译参数、Clang/SDK/系统版本、架构与生成二进制摘要。本机没有执行这条命令。

[固定 XNU 头文件声明核对](header-references.json)确认了所用函数与字段的公开源码声明，不能替代目标 SDK 编译和 ABI 验收。

```sh
xcrun clang -std=c11 -O2 -Wall -Wextra -Werror sampler.c -lproc -o /absolute/new-native-sampler
shasum -a 256 sampler.c /absolute/new-native-sampler
```

[sampler.py](sampler.py)需要从拥有两个根进程的同一 Python 控制器导入。调用方继续负责启动/结束应用与 Bun，并验证原本的窗口、请求、账号和磁盘行为。`roots` 按 `rust`、`tk_python` 顺序提供 `role`、`pid`、`born`、`image`、`sha256`；`bun` 提供 `image`、`sha256`。image 使用已经审查、不可变的实际执行文件路径，Aqua 的 Framework runtime 应沿用现有已审查的映像解析结果，不从任意观测到的路径反推允许项。

```python
from sampler import NativeSampler

# roots/bun 来源于控制器自己的 Popen、已核对的映像和出生记录。
with NativeSampler(helper, helper_sha256, roots, bun, fresh_output,
                   period_ms=100, max_samples=1000) as observer:
    existing_idle_phase()
    observer.mark("load")
    existing_unchanged_workload()
    observer.mark("rest")
verified_samples = observer.report
```

三个实际往返必须把 C 的 Mach 时间转换值包含在 Python `monotonic_ns` 的发送/接收区间内，且与文件 header timebase 相同。验证完成后才记录 phase。边界处与某 phase 相交的样本保守地计入该 phase，避免丢掉开始负载时的峰值；这与原线程按读取前 phase 标签分类的方法有区别，两种目录模式必须都用相同的新观察器再比较。

输出旁保存 `.inputs.json`、`.control.json` 和 `.stderr`。输入记录包含声明的 image/hash/device/inode、helper 摘要与供审阅的源码摘要；源码与可执行文件的构建对应关系还须由原生构建记录证明。控制记录包含真实时钟往返、phase markers 和校验汇总，失败时汇总为空。输出必须使用新的 basename，原始或失败产物不会被覆盖。Python 只关闭自己启动的 observer，应用进程仍由原控制器管理。

## 第一次 macOS 验收

先用明确标记的自有测试根和唯一真实 Bun 验证 ABI 与控制协议，分别采集普通空闲和受控 GIL 忙循环。GIL 对照可在控制器中短时增加 `sys.setswitchinterval` 后执行纯 Python 忙循环，并在 `finally` 恢复原值；只用于观察器诊断，不能带入正式负载或修改应用设置。保留相同控制器中的原线程采样作对照，同时记录两者开支及实际间隔。即使独立 C 进程仍有延迟，也须如实记录，继续区分 OS 定时/调度和 GIL。

随后验证错误出生时间/错误 image、第二个 Bun、树成员变化、控制器退出、输出失败及普通停止均拒绝或清理正确。缺失或错误时钟 round trip 不得产生 phase 资源结论。只有这些原生检查完成后，再考虑显式接入现有 fixture，保留全部 30 并发、33 次上传、窗口、凭证、备份与进程身份验收。还需复用现有 CPU 忙循环校验，不能仅凭时钟同步把原始 CPU Mach 字段称作纳秒。

## 本机已执行的检查

Python AST、现有六轮间隔复算和 [10 项离线拒绝检查](test_validate.py)已执行。用临时副本故意放宽遗漏时限检查时，对应测试必须真实失败。C 的 SDK 编译、真实 libproc/时钟行为、采样开支及 GIL 对照均未执行，后续原生验收完成前不能宣称工具可用于可信的 macOS 预算。

```sh
python3 -B -m unittest discover -s . -p 'test_*.py' -v
```
