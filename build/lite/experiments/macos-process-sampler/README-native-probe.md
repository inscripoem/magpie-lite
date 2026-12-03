# 独立采样器的原生 macOS 验收入口

这是 [c54cc99b3 原型](README.md)的有限验收入口。[首次原生工作流的两次尝试](run-47089844750/attempt-2/README.md)均未执行 SDK 构建或原生采样：第一次没有取得 runner，第二次在离线测试的临时目录符号链接检查中失败。不能据此报告可用的原生采样开销或 Magpie 资源数字。既有原型、历史证据和正式 30 并发夹具均保持原样。

[手动工作流](../../../../.github/workflows/lite-macos-sampler-probe.yml)固定 macOS、Bun 1.4.2 和 100 ms 请求周期。它没有 push/PR 触发、周期输入、自动重试或忽略失败选项。checkout 不保留凭据，权限为 contents:read。离线测试前即建立归档目录；`set -euo pipefail` 下的 `tee` 保存 offline.log，测试失败仍非零退出。无论结果是否成功，`always()` 上传该目录及已产生的 report、probe.log。

## 实际要运行的内容

[probe.py](probe.py)先核对[源码清单与 macOS Bun 摘要](probe-inputs.json)，再用目标机 `xcrun`/Clang 和 SDK 实际构建 `sampler.c` 与 [fixture.c](fixture.c)，参数包含 `-std=c11 -O2 -Wall -Wextra -Werror -lproc`。归档完整命令、Clang/SDK/系统/架构、检出提交、源文件及两个新二进制摘要。没有交叉编译替代原生验证。

每例由同一个 Python 控制器直接启动两个真实 C 根进程。第一个根包含一个运行 [worker.js](worker.js)的真实 Bun 子进程和一个额外 C 后代，第二个根包含一个额外 C 后代，共五个已知 PID。就绪记录来自这些新进程自己的原生出生时间，并与控制器的 Popen PID、PPID 和构建映像绑定。原型中的 `rust`/`tk_python` 是继承的角色标签；这里没有 Rust 网关、Python/Tk 窗口或模型请求，数字不能作为 Magpie 内存基准。

`idle` 正例保留真实空闲。`gil` 正例短时把控制器的 Python switch interval 设为 0.4 秒，执行约 1.2 秒控制器 CPU 的纯 Python 忙循环，并在 finally 恢复原值。原应用不存在，正式负载不会收到该设置。同一个控制器中的原版 Footprints/Sampler 收集逻辑同时作对照，线程终止使用有界 join。原始 C JSONL、原线程 samples、三次 Mach/Python 往返、phase markers、实际间隔、漏周期和 observer 自身开销均保留。

只有新 C 观察器的严格校验完整通过、全部已知 PID 在每个样本中出现、原线程没有丢失进程且两棵树正常清理，正例才标为 passed。即使只遗漏一次请求时限，也保留原始数据和 missed 计数，可信资源汇总保持空，整次 probe 非零退出。不会选择较宽周期、重跑取最佳结果或把漏周期误算作身份拒绝。共享 runner 若不满足该周期，应先分析归档诊断。

## 实际拒绝检查

七例使用同一 SDK 构建与受控子进程，分别验证错误出生时间、错误预期 image、把自有孙进程误声明为直接根、第二个真实 Bun、已启动的根退出、控制管道 EOF、已有输出文件。

每例必须看到原生观察器的退出码 2、与该条件对应的明确 C 拒绝原因、没有完成 footer 或可信汇总。Python 自己的错误、超时、SIGTERM 或漏周期都不能冒充成功拒绝。已有输出必须逐字节保留。

fixture 只向自己创建且尚未回收的 fork 子进程发送信号，并记录 waitpid 回收的完整 PID 集。若需要强杀，清理检查失败。控制器有最终紧急清理，只有声明过且出生/image 仍相符的孩子才可收到信号；用到这一路径同样使该例失败，不能把收尾动作当作正常通过。

## 审核后运行

维护者选择已审阅分支，在 `Lite macOS independent sampler probe` 手动触发。本轮准备阶段没有自行 dispatch。入口等价于：

```sh
python3 -B -m unittest discover -s build/lite/experiments/macos-process-sampler -p 'test_*.py' -v
python3 -B build/lite/experiments/macos-process-sampler/probe.py \
  --repo "$GITHUB_WORKSPACE" --bun /absolute/bun-1.4.2 \
  --out /absolute/new-native-probe-report
```

输出中的 `summary.json` 只有九例全部实际通过才为 complete:true。构建/源码/CPU 单位校验失败也保存 incomplete 汇总与已产生的日志。观察器身份或 cadence 失败的正例保留原始 trace，只输出 cadence 诊断，不放宽校验器生成资源结论。最终验收还需核对工作流 run/head/attempt、产物 SHA/CRC 和所有原始结果，不能只看工作流颜色。

`checks.json`、`offline-green.log` 和原 `SHA256SUMS` 是 c54cc99b3 原型阶段的历史记录，本次没有改写。`probe-preparation.json` 和 `probe-offline-green.log` 保留 dc9effeed 的入口准备历史；其 source 摘要不代表修复后的文件。临时 root 规范化、显式符号链接正反例、Linux TMPDIR alias 的修复前失败与修复后 17 项通过、早失败日志归档检查，另存于 `probe-symlink-preparation.json` 及同名前缀日志。`probe-SHA256SUMS` 列出当前文件摘要。实际 macOS SDK 与九例验收仍待新工作流执行。
