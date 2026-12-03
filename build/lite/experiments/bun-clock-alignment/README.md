# 独立 Bun/Python 时钟区间实验

这个 Linux 小实验验证 nonce 往返、同 VM 的相对时间捕获、偏移区间求交和拒绝规则。它不修改或加载已冻结的 observer/native sampler，不运行网关、插件、UI、Mach 或 30 并发负载，也不推测 Mac 精度。

[固定输入](pins.json)锁定实际 Linux x64 Bun 1.4.2 的可执行文件 SHA、完整 revision 和上游计时源码。Bun 的 `performance.now` 与 `hrtime.bigint` 来自同 VM 的 `origin_timer.elapsed()`，不是系统绝对 epoch。此实验产生的 offset **只能用于这个实际 Bun PID、出生身份、源码和已包围的时间段**，不能挪给另一个 Bun 进程或正式 observer。

## 机制

Python 直接拥有 Bun 子进程和私有 stdin/stdout pipe。每次预先生成 128 位随机 nonce，序列化小于 256 字节的请求，再读取 `monotonic_ns`，一次写入管道。Bun 验证 session/序号/nonce，在固定表保存 `performanceBefore`、拆成高低32位的 `hrtime` 和 `performanceAfter`，然后才回 nonce ACK。ACK 不包含时间。Python 在完整 ACK 到达后、JSON 解析及身份检查之前读取 `monotonic_ns`。捕获发生在发送/接收的因果区间内，调度、解析和管道开销都留在这个区间中，没有假设对称延迟。

Bun 的时钟数据只在收到 finish 后写入私有 JSON。表为 32×9 个 Float64，固定 2,304 字节；超限、错误 session/序号/nonce、提前 EOF 或不完整数量均不能产生有效记录。协议为实验私有 pipe，唯一写入者是此 Python driver，不是公共网络接口。driver 和 peer 都限制请求长度。代码不调用 GC、heapStats、修改响应读取器或建立业务请求。

六次有序捕获分为 pre/post 各三次，中间只有 10 ms 的空闲间隔。两组均不是正式计时或负载阶段。对每个精确 JS 纳秒值 `J` 与 Python bracket `[S,R]`，偏移范围为 `[S−J,R−J]`。使用**全部六个范围**的交集，不挑选最低 RTT、不丢弃矛盾值，也不拟合斜率强行对齐。范围为空或宽于预先声明的 2.5 ms 上限则拒绝。这个上限只是实验接受参数，不是本机实际精度或 Mac 精度结论。

同一捕获的 hrtime 还必须落在 performance 两次读取的包围内，并显式保留 double 舍入容差。`map_interval` 只映射已校准 JS 起止范围内的事件，返回区间，不输出伪精确的绝对瞬间。短实验的 offset 一致性不等于长时间 drift/suspend 证明，更不等于已经对齐 native Mach 采样。

## 身份与私有证据

每个 case 新建 mode 700 目录、session 标记和只读 peer 源码副本。Bun 自己计算实际执行源码 SHA，与父进程 manifest 和 ready 消息核对。JSON 用 `wx`/mode 600 创建；写入时复核目录设备/inode。所有子进程在隔离 HOME/cwd 下运行，环境只保留少数系统变量，不读取模型凭证，不访问真实用户配置。

Python 和 Bun 都保存 `/proc` 的真实 PID、PPID、start ticks（不冒充纳秒）、boot ID、实际 exe 路径、设备/inode 和可执行文件 SHA。Bun 必须是指定的固定 executable，直接归属于该 Python。每次 ping 的 bracket 外复核 Bun 身份，结束前再次核对映像 SHA；Python 起止身份也必须相同。每个 case 保存全部实验文件的源摘要、实际 Bun/Python 身份、原请求/ACK、私有 clock JSON 及退出状态。缺文件、未知身份、变化映像、不完整捕获或异常 stderr 都不能被解释为空或成功。

## 执行

只能在独占的小型功能 slot 中运行，不与正式测量并行：

```sh
exp="$PWD/build/lite/experiments/bun-clock-alignment"
bun=/absolute/reviewed/bun-1.4.2
python3 -B "$exp/check.py" --bun "$bun" --out /absolute/new-private-evidence
python3 -B "$exp/verify.py" /absolute/new-private-evidence/positive
```

`check.py` 顺序启动三个实际 Bun：一个六次正例，以及错误序号、错误 session 两个实际协议反例。另在明确标记 `synthetic-rejected-*` 的副本中注入 nonce/PID/出生身份/源码错误、矛盾偏移、过宽区间、缺失及不完整记录；它们是验证器故障注入，**不是实际时钟观测**。原正例字节保持不变。所有子进程都等待退出，超时只清理本次直接拥有的子进程。

当前只准备上述机制和小范围验证。接入真正业务 Bun 的同 VM、nonce处理、Mach校准链及实际插桩开销，必须是新的、单独审查的派生实验，不能复用这里独立 peer 的 offset 或把数据合并进既有 30 并发证据。

已在独占 slot 中执行一次上述 `check.py`：三个真实 Linux Bun 进程的正例/协议反例通过，八类明确标记的 synthetic 故障注入均被拒绝。正例六次捕获的区间交集宽 85,357 ns，仅覆盖该 VM 约 13 ms 的观察跨度；这不是 ±85 µs 的绝对精度保证，更不是 Mac 精度。原始数据、被测源码快照及 SHA 见[归档](../../../../docs/checks/2026-12-03/bun-clock-alignment-linux/README.md)。没有追加长时间或负载试验。
