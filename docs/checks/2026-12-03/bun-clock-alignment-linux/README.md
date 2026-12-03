# Linux Bun/Python nonce 时钟小实验

一次独占的小型功能命令已完成。范围仅为独立 Linux x64 Bun 1.4.2、Python、私有管道和时钟区间验证；没有加载网关、插件、UI、冻结 observer/native sampler，没有 Mach、30 并发或正式资源负载。

[原始检查结果](cases/checks.json) · [正例证书](cases/positive/certificate.json) · [Python 原始请求/ACK/身份](cases/positive/capture.json) · [源摘要](source-sha256.json) · [被测源码快照](source) · [实现说明](../../../../build/lite/experiments/bun-clock-alignment/README.md)

正例六次 nonce 捕获全部参与区间交集，没有丢弃较慢或矛盾记录。得到的 Python monotonic−Bun 相对时钟偏移为 **[55,634,601,087,263，55,634,601,172,620] ns**，区间宽 **85,357 ns**。Bun 观察跨度从 91,120,131 到 104,066,665 ns，约 13 ms；六次管道往返分别约 1.190、0.149、0.085、0.347、0.185、0.096 ms。

这不是“±85 µs 的绝对时钟精度”，更不能推断 Mac 精度、Mach 对齐、长时间 drift/suspend 行为或业务负载下的误差。Bun 的时钟是每 VM 原点后的 elapsed。此 offset 只属于正例的实际 PID **381736**、出生身份、源码及已包围时间范围，不能复制给另一个 Bun/VM 或正式 observer。映射函数也拒绝不同 subject/source 和范围外的事件。

正例真实 Bun 映像 SHA 为 `a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c`，完整 revision 为 `744846f844374847c902b5e7fd59b4342a51ef99`。Python 实际映像 SHA 为 `fa67443527ed9647f760d807e2a38f26340757123e643c4639cf273ed15d5ea7`。原始报告保存双方 PID、PPID、`/proc` start ticks、boot ID、真实 exe 路径/设备/inode、起止 SHA 及每次 ping 外的 Bun 身份核对。Python 声明的时钟为 `clock_gettime(CLOCK_MONOTONIC)`；没有把 start ticks 当成纳秒。

| 案例 | 类型与结果 |
| --- | --- |
| positive | 一个实际 Bun，六次 pre/post 捕获，正常退出并通过独立核验 |
| real-rejected-sequence | 第二个实际 Bun 拒绝错误序号，保存 invalid 私有输出并以 2 退出 |
| real-rejected-session | 第三个实际 Bun 拒绝错误 session，保存 invalid 私有输出并以 2 退出 |
| synthetic-rejected-* | 八类明确标记的副本故障注入：nonce、ACK PID、出生身份、源码、矛盾偏移、过宽区间、缺文件、不完整记录；全部拒绝 |

synthetic 副本不是新时钟观测。其中 disjoint 特意构造无交集；wide 保持有序且时钟单位一致，但共同偏移宽达 20 ms，因超过预先声明的 2.5 ms 上限而拒绝。它们不含可用证书，`synthetic-case.json` 标明来源和故障。原正例保持字节不变。两个真实协议反例也没有被当成有效时钟记录。

测量请求先在 Python 读取发送时间，再写入私有 pipe；Bun 在同一 VM 捕获后才回 nonce ACK，时间值仍只在 finish 后写到私有 JSON。Python 在 ACK 完整到达后、JSON解析与身份检查之前读取接收时间。每个 `J` 的偏移为 `[发送−J，接收−J]`，不假设往返对称，也不把区间中点当作观测事实。performance/hrtime 同 VM 包围关系和舍入容差单独核对。

归档保留 **66 个原始文件的原字节**及全部六个被测源输入快照，各 case 的 manifest 与源码 SHA 完全一致。实际采集时使用新的私有目录、隔离 HOME、固定 source/Bun SHA、`wx`/mode 600 输出，nonce/session 都是合成挑战值，不是模型凭证。[原始树权限记录](original-modes.json)保留采集后归档前的状态。Git 只保留有限权限信息，回放应在私有副本恢复权限，不修改原始数据：

```sh
archive="$PWD/docs/checks/2026-12-03/bun-clock-alignment-linux"
private=$(mktemp -d)
cp -R "$archive/cases/positive" "$private/positive"
chmod -R go-rwx "$private/positive"
python3 -B "$archive/source/verify.py" "$private/positive"
```

这个回放只校验历史 JSON、身份记录和源码摘要，不启动 Bun，也不重新证明当前机器的时钟或原始文件权限。真正接入业务进程还需新的同 VM clock 机制、实际 Mac 校准链和单独插桩开销验收。现有 observer、采样器和 30 并发证据均未改动。
