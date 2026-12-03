# 两个真实插件与四账号的30并发对照

已在明确的独占 slot 内执行唯一一次预定五对 GR、RG、GR、RG、GR：十轮全部通过，保留全部轮次，没有重试或筛选。原始记录目前位于 `/workspace/scratch/lite-multiple-installed-load/formal-five-pairs-serve-v4`；同级保留四账号预检与工具失败。仓库另保存了[报告、验证结果和输入摘要](../../../../docs/benchmarks/2026-12-03-linux/rust-two-plugins-headless/)，但没有保存逐轮原始采样；该工作区之外不能只用摘要声称完成独立复核。已转入产品交付。

Go 整树 load PSS 采样峰中位数445.375MB、最大453.379MB，Rust4896为109.099MB、最大115.362MB。Rust尚未达到100MB，且**没有实现Go本地请求/用量日志持久化**：Go每轮真实落盘34条，Rust没有该日志。这是受限原型的资源下界，不能作为完全兼容目标已经完成的证据。默认runtime没有改变。

## 固定输入与负载

固定 B6 Go `362b4683…`、Rust `4896d605…`、Bun1.4.2 `a83d2637…` 和完整B6 catalog。两边均以 `serve` 启动单gateway，没有额外GUI Web服务。Go用原分帧宿主 `126add…`，Rust用已功能验证的半关闭套接字宿主 `be117…`。两条路径同时改变网关与传输，差值只能归因整条候选路径，不能全归因于Rust语言。

使用 B6 两份原样实际测试模块 FakeCo/RenewCo、原版四个账号，不是新造的load应答。公开身份来源为已封存Go功能oracle的 `result.json`（SHA `57ef101f…`）与原始四行 `logins.boot.json`（`d0c839c7…`），逐字节固定；旧oracle的web服务不用于本轮资源基线。

| 实际插件 / 原账号 | 厂商凭据（仅合成） | 正式并发数 | 厂商模型 |
| --- | --- | --- | --- |
| FakeCo / few API | few | 8 | fake-1 |
| FakeCo / many API | many-4567 | 7 | fake-1 |
| RenewCo / one OAuth | synthetic-renew-one | 8 | renew-1 |
| RenewCo / two OAuth | synthetic-renew-two | 7 | renew-1 |

job顺序为 few、one、many、two 轮转，每插件15条。每条1024个4096字节文本事件，共4MiB；客户端每读16KiB暂停5ms。逐事件校验全部字段、公开model、顺序、单次finish/DONE、正文与完整SSE wire SHA；厂商账本恰好30条，逐条验证真实Authorization、路径、模型、消息标识及FakeCo账号模型范围；RenewCo不得带FakeCo的loader头。

每轮新建临时HOME，恢复相同原版Go登录字节和原样模块。auth来自冻结双插件seed，仅在本轮新HOME内把两个OAuth expiry设为 `4102444800000`（2100-01-01 UTC，在JS Date范围内）。ready、预热后、load前、load后读取实际文件，四次两个值必须相同，前后文件SHA一致，续期日志为空。没有真实供应商请求或用户私有配置。

进入idle前逐账号顺序执行一条完整4MiB预热流，无消费暂停，预热正文/hash/事件/厂商scope同样严格核验，单独保存账本；之后检查auth并idle2秒。原标准逐模型预热；本轮两个模型对应四个账号，因此预热4次，不能混成原预热次数。四账号preflight也做这四条完整预热，再做四条16KiB小load流；它不是30并发资源结果。Rust实际native上传数分别为预检8、正式34，Go没有该socket上传。

两边均用原标准隐私设置：`settings.noStats=false`、`MAGPIE_NO_STATS`未设置、`DO_NOT_TRACK=1`。noStats控制外部统计遥测，不是本地用量日志开关。Go日志的大小、行数和SHA是在临时HOME删除前实际观察的元数据；未复制日志原字节，不能声称离线重算了日志SHA。

## 采样与安全清理

直接执行实际Bun，不用常驻Python宿主转发器。Popen后立即外部采整棵gateway子树，采到的子进程全部计入；steady idle/load必须恰好一个gateway和一个实际Bun。绑定PID/birth、Bun ELF inode/SHA和host脚本SHA，禁止中途换宿主或漏算常驻helper。

采样器每次snapshot后等待100ms，**不是保证每100ms完成一次**。分列startup、warmup、idle2秒、load、rest1秒，保存每次snapshot开始/结束、阶段边界、最大起点间隙和最长snapshot耗时。Go load最大起点间隙445ms，Rust1530ms；Rust最长snapshot1430ms、各轮load仅12–16个snapshot，Go26–31个。进程树不是同一瞬间原子读取；跨阶段snapshot按开始阶段归属。因此内存只报告采样峰，可能漏掉短峰，不支持连续绝对高水位、严格100MB上限或精确瞬时降幅结论。CPU是采到的进程CPU增量，首末未观测区间不计入；100ms间隔内的短命startup进程也可能漏采。

启动前SET/GET Linux subreaper并验证pidfd接口，拒绝未解释的既有驱动子进程。每轮私有HOME/XDG随机非凭据marker、启动窗口、root PID/birth、ELF身份和host SHA共同约束归属。即使gateway在Bun首次采样/注册前退出，收养子进程也逐项归因，再用pidfd打开后复核身份并发送信号；不按basename、数字PID或PGID盲杀。未知归属标uncertain、拒绝allExited并中止后续轮次。gateway提前退出无论是否清理成功都使本轮失败。最外层finally先清理再写采样/结果，保留主异常、采样、写盘与清理的复合错误。

11项小guard包含协议/账本、原始参考SHA、Date范围、构造采样器失败、ENOSPC、复合异常和身份复用拒绝。另有实际固定Bun在未注册前丢失父进程的Linux收养/pidfd回收证明。早期预检的工具NameError及成功清理原始记录保留，它不是插件行为red或被筛掉的正式性能轮次。

## 复核入口

`compare.py`定义四账号来源、严格流/厂商账本、新状态、实际进程和固定五对；`ownership.py`实现Linux归属/pidfd回收；`orphan_guard.py`只验证内核故障路径。独立`verify.py`不导入launcher/client/vendor/sampler，重算原始账本、采样、阶段边界、分组中位数和P95；`report.py`只汇总完整通过复核的五对。

```sh
python3 -B build/lite/experiments/rust-multiple-installed-load/verify.py \
  /workspace/scratch/lite-multiple-installed-load/formal-five-pairs-serve-v4 \
  --report /workspace/scratch/lite-multiple-installed-load/formal-five-pairs-serve-v4/report.json
```

`inspect`只读校验输入，`preflight`启动四账号小功能，`run`执行固定五对正式负载；启动任何应用/负载前仍需协调独占slot。没有catalog index、allocator flag、smol、diagnostic、heapStats或强制GC，短周期内默认Bun heavy watcher未触发。

这里只验收Linux无窗口Chat流、稳定凭据及这两份模块。macOS/Windows/GUI、同步迁移、并发OAuth续期、动态baseURL、独立后台通知调度、其它协议与完整插件生态不在本轮范围；Rust缺失的本地usage能力必须先补齐，才有资格讨论完全兼容目标。
