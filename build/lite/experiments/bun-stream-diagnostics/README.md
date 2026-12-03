# Bun 流式尖峰的有限标量诊断

这是独立实验 overlay，只接受已测量的 `3b4ded79…` socket host 或 `aeca6e9a…` 目录适配 host。它生成字节不变的 control 和单独的 diagnostic host；不修改生产 runtime、已提交的 Mac runner、工作流或历史证据。[问题与来源](../../../../docs/checks/2026-12-03/rust-macos-native30-catalog-pair/README.md) · [已审查输入](pins.json)

当前 Mac 数据是 indexed 峰值中位 124.15 MB，前两轮 Bun 的初始尖峰约 83 MB，且采样有最大 603 ms 间隙。不能用第三轮的一次 96 MB 认定达标。本实验只准备观测，不声称已降低内存或解释尖峰。

## 插入点与作用域

| 原始位置 | 新增观测 |
| --- | --- |
| `fetchAs` 开始、原 fetch 返回、原 head 控制消息 await 前后、原 catch/finally | 唯一数字 RPC ID、setup/response/head 的时间点、失败标志、退出时间 |
| `uploadSocketResponse` 入口/原 finally | socket 路径、确认和 source-half-close 标志 |
| 原 for-await 每个 chunk 的原首个 length 读取后及原迭代 try 的 finally | chunk 数、完整长度、长度直方图、逻辑持有字节及同时持有峰值 |
| 原 socket.write 前后、原 partial-write await 前后、原 drain 回调入口 | 写入次数、请求/接受字节、部分写入、等待次数/总时长/最大时长及 drain 数 |

没有新增 await、Promise、定时器、读取器、body 队列或 Buffer 转换。`for` 条件里的原 `data.byteLength` 与原 empty-check 的 `bytes.length` 通过数字局部变量复用，避免多读 getter；不额外访问 `.buffer`。观察器只接收数字/布尔值及数字 handle，从不接收或保存 record、Response、chunk、Buffer 或 view。原 async scope 中仍只有原有流引用，新增变量是标量。控制流、每次原写入、原 abort、异常与 socket 半关闭继续执行。header/footer 写入计入总 write 字节，它与 body 的 chunk 字节是不同指标。

“逻辑持有字节”从 chunk 转换后到该迭代的 finally，不等于 JSC 可达 backing、native fetch 队列或物理常驻内存。等待指现有 partial-write Promise 的暂停段。合法失败时开放的 head/wait 标为 censored；正常预算 verifier 拒绝这些记录。已完成请求的晚到 drain 仍归入原 ID，不能重新分配给复用 active slot 的新请求。

## 有界记录及失败关闭

64 个 active 槽在请求结束后回收；128 条独立历史保留每个原 RPC ID，旧历史从不覆盖。30 个并发外的两次串行预热和一次切号后请求各有自己的历史，不占用已经释放的 active 槽。每条请求 32 个数字字段、16 档完整长度直方图，最后一档没有长度上限。任何合法大分片都按完整 Number 长度记数，不裁正文、不把长度截到桶上界。

时间格为 4096×25 ms，从首次观测的 fetch 开始，最大 102.4 秒，每格保存事件数、逻辑持有峰值/末值和等待者峰值/末值。没有事件的格是未观测区间，不能把零当成该时间段没有 live 字节；分析需携带前一个有事件格的末值，同时保留未知边界。峰值是 hook 观测，不是连续 GC/native 内存采样。

collector 的固定 TypedArray backing 为 **204,928 字节**，起止时钟锚点另 **96 字节**。模块、函数和对象自身的堆开销另计。槽、历史、时间范围或安全整数耗尽、重复/未知 ID、状态不平衡、时钟失败等会把整个诊断标为 invalid 并停止记录。**无效状态不抛入原数据流，不改变生产错误，不中断或丢弃正文。** 独立 [verify.py](verify.py) 拒绝任何无效、不完整、缺失或身份不符的输出，不能用部分记录推断低峰。

输出只在原 host 正常结束 pending 工作、触发 process exit 时统一创建。写入新私有目录中的 `stream-diag-PID.json`，使用 `wx` 防止覆盖；目录必须有准备标记、当前用户所有且无 group/other 权限，HOME 必须是 `magpie-lite-bench-*`，且显式 socket fixture 开关成立。强杀、输出失败、缺少文件均无有效诊断。记录不含 headers、URL、账号、凭证、错误文本或响应内容。

## 时钟能说明什么

hot hook 只使用 `performance.now()` 数字；记录有首次 fetch 对应的 `originPerformanceMs`。起止各有一组 `performance.now()` 读数包围 `hrtime.bigint()` / wall clock 的固定锚点，hrtime 拆成高低 32 位保存，避免 53 位精度损失。BigInt 只出现在两次锚点，不在每个 chunk 上分配。

可以比较同一 JS 进程内的顺序和相对等待。当前 `crossProcessClockIdentityVerified=false`：没有证明它与未来 native sampler 采用同一 OS clock，不能只靠 Date.now/timeOrigin 声称亚毫秒绝对对齐，也不能排除 suspend、wall-clock 调整或事件循环阻塞。后续集成必须验证 clock domain，保留锚点读取跨度/转换误差，并将 source/PID 与独立 sampler 的出生时间和可执行文件身份关联。JS 输出本身不能证明 PID 未回收、不能取代原生完整子树归属检查。

## 准备与离线验证

```sh
exp="$PWD/build/lite/experiments/bun-stream-diagnostics"
host=/absolute/reviewed/catalog-adapter/host.js
bun=/absolute/reviewed/bun-1.4.2
work=/absolute/new-independent-overlay
python3 -B "$exp/prepare.py" --host "$host" --out "$work"
"$bun" "$exp/test.mjs" "$work"
"$bun" "$exp/test-network.mjs" "$work"
python3 -B "$exp/check_guards.py" --host "$host" --bun "$bun"
```

`prepare.py` 核对原始源码，要求新输出目录，并记录 control/diagnostic/辅助源码摘要；原有 await 及 Buffer 转换保留。121 个 `await ` 是额外核对的词法匹配数，不冒充完整 AST 计数。`test.mjs` 在真实 Bun 内抽取实际上传/fetchAs 函数，比较完整 wire、每次 write 请求、0/partial write/drain、custom getter、原异常对象、abort、502 半关闭和坏 ack；同时验证实际 Response/ReadableStream 的 head 路径、溢出诊断仍完整交付 body、100 条串行请求的 slot 回收与历史、大标量及边界拒绝。它使用受控假 socket 来强制每个分支。`test-network.mjs` 另用真实 Bun TCP API 运行小型单请求环回 complete/source-cut，对比规范化端口后的全部字节，覆盖接收端 pause/resume；不把它当作真实并发压力或 drain 性能结果。

`check_guards.py` 用隔离 HOME 执行 collector/installer 的小型退出采集，不启动原插件 host，检查输出、时钟数据、独立 verifier 与拒绝分支。所有网络都是本机合成 fixture，不使用模型凭证。未新增远端 CI，也没有执行 30 并发或正式计时。

获得独占的小型功能复验 slot 后，可用 `python3 -B "$exp/run-offline.py" --host "$host" --bun "$bun" --out /absolute/new-offline-report` 顺序执行上面的检查，固定实际 Bun SHA/revision，并保存小型独立日志。它不是性能比较入口，不应与正式套件或其他运行时测量并行。

本次已在独占 slot 中完成此顺序命令，Linux x64 的实际 Bun `1.4.2+744846f84`（SHA `a83d2637…`）通过全部三个脚本，包括原 `length`/`byteLength` getter 次数、晚到 drain、真实 TCP 和独立拒绝分支。[原始离线结果](offline-result.json) · [本次源码摘要](offline-source-sha256.json)。这是抽取函数及小型 API 的验证，不是完整网关/插件/UI 运行，也不能代替 Mac 的 source/PID/clock 联合验收。

## 插桩开销尚未验收

当前只验证功能与记录边界，`formal_overhead_measured=false`。后续独占 Mac 对照必须使用同一实际 Bun、网关、目录模式、Providers UI、账号种子和 30×4 MiB 负载，对原版与诊断版交错各三轮。两侧均需核对所有流/凭证/窗口/33 上传/备份，以及完整拥有进程的原生指标；报告 source/SHA/PID，比较采样峰值、CPU、首字节和完成延迟，另列 hook 次数、固定 backing 和输出开销。原版无 overlay，预分配开支不能从诊断内存中手工扣除；即便只有约 200 KiB backing，也可能改变自然 GC 时机，不能据此认定总扰动同样小。

分类计数如需补充，先使用无显式强制 GC 的接口并保留缓存/重叠限制。禁止在此 overlay 调用 heapStats、Bun.gc 或 allocator collect。已有 --smol、直接写入视图与原生读取器的负结果不因这份诊断准备而改变。正式开销对照未完成前，不把插桩运行混入默认资源预算。
