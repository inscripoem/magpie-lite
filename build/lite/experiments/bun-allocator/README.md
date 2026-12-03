# Bun 立即归还空闲页面的否定对照

固定 Bun 1.4.2 的 `MIMALLOC_PURGE_DELAY=0` 没有降低这次 30 并发峰值。三对交错的 Linux 无窗 Rust/Bun 测量中，原 100 ms 设置的峰值 PSS 中位为 **83.64 MiB（87.71 MB）**，立即 purge 为 **92.94 MiB（97.45 MB）**。这组结果不支持把该选项设为 Lite 默认值。正式运行时和既有实验均未修改。

## 源码与真实选项确认

Bun 固定 revision 为 `744846f844374847c902b5e7fd59b4342a51ef99`，实际 Linux 文件 SHA-256 为 `a83d2637…`。它报告的 mimalloc revision 是 `6a64e1ba7f5b2130d4efccb67ec87fd0003f0f6a`，原生 verbose 横幅为 v3.5.0 release。[空 VM 原始输出](evidence/2026-12-03/empty.json)中，对照的 `purge_delay` 为 100，候选为 0，其余打印出的 allocator 选项完全相同。这个独立确认使用全新临时 HOME，未调用 GC 或 heapStats。正式功能和负载阶段没有开启 verbose。

mimalloc `options.c` 的状态机把环境设置标为 initialized；`arena.c` 的 `mi_arena_purge_delay` 明确规定负值禁用、0 立即 purge、正值为毫秒延迟。`mi_arena_schedule_purge` 的 0 分支直接处理已经空闲的范围。这改变的是空闲页面归还策略，不能提前释放仍被插件持有的对象。

对固定 Bun 的 `src/` 与 `scripts/build/` 下 3,165 个 `.rs/.cpp/.c/.h/.ts/.zig` 文件进行了只读扫描，共 68,492,482 字节。唯一的 `mi_option_set` 调用是 debug `show_errors=1`，其余匹配是 FFI 注释及声明，没有发现 `purge_delay` 覆写。所审查的固定 WebKit malloc 桥也没有选项 setter。[扫描摘要、匹配点与范围](evidence/2026-12-03/source-audit.json)、[完整扫描清单 gzip](evidence/2026-12-03/bun-option-scan.json.gz)、[精确 Git blob 来源](evidence/2026-12-03/reviewed-source-files.json)均保留。没有复制这 68 MB 源码。原生 verbose 是初始化时的确认；本报告没有通过后续 plugin hook 中的原生 getter 再次回读该值。动态 `mi_option_get` 符号没有导出，未为读取它而调用影响回收的接口。

平台范围不同。Bun 的依赖构建开启 Linux 全局 malloc 覆盖；macOS 为 NAPI/系统框架关闭该覆盖，Windows 也关闭全局 CRT 覆盖。非 ASAN 的 Rust 全局分配器和 JSC 的 mimalloc heap 仍使用 `mi_*`，Windows 的若干 C 依赖另有 allocator hook。这个选项不覆盖所有直接 VM 映射或内核缓冲，Linux 结果不能替代 macOS/Windows 原生实测。

## 同一已安装插件与原版 pin

两侧使用包含 Unicode 账号修正的同一个 Rust 二进制 `b77e9909…`，同一个真实 Bun、同一个 B6 套接字 host 及按提供商读取的索引。一个已安装 FakeCo 包、两个原 Go 公开账号 ID 和 pin 保持相同。目录准备发生在采样之外，原始目录字节仍完整保留。[输入锁](pins.json) · [准备记录](evidence/2026-12-03/adapters/prepared.json)

启动器只为 Bun 子进程明确设置 `MIMALLOC_PURGE_DELAY=100` 或 `0`，拒绝继承额外 allocator 选项。每次 exec 前记录 PID、配置摘要及真实 Bun 摘要。该 PID 保持到 Bun exec，资源采样确认实际映像，随后逐轮将它与全部样本、唯一索引接受记录绑定。两侧经过相同启动器和相同修改后的 host，未将启动器 Python 进程另留在应用树中。

两组严格[功能对照](evidence/2026-12-03/contract-control/result.json)与[候选对照](evidence/2026-12-03/contract-purge-zero/result.json)均通过完整模型字段、刷新、Go 原始公开 ID、pin、账号范围、别名和错误路由核验，各有 5 次正常完成的实际 socket 上传。6 个独立启动器守卫覆盖注入、来源变化、真实目录、外部服务、继承选项和符号链接报告拒绝。首次守卫运行的测试辅助断言错误地要求继承的 purge 变量不存在，已改成检查拒绝后环境原样保留；未把那次失败称为通过。

## 三对标准负载

顺序为 control/zero、zero/control、control/zero。每轮 30 条同时请求，两个原 pin 各 15 条，每条 4 MiB 文本、1,024 个内容事件、一次 finish 和一次 DONE。客户端每读 16 KiB 暂停 5 ms。六轮 180 条完整流的正文及完整 wire 摘要相同，实际厂商凭证、模型和账号范围均匹配。所有 180 次套接字上传正常结束。[原始负载与样本](evidence/2026-12-03/paired) · [独立复算](evidence/2026-12-03/verified.json)

| 选项 | 每轮整树峰值 PSS MiB | 峰值中位 / 最大 MiB | 采样 CPU 中位 s | 首字节 P95 ms | 完成 P95 ms |
| --- | --- | ---: | ---: | ---: | ---: |
| 100 ms | 83.64、81.71、86.88 | 83.64 / 86.88 | 1.40 | 1,875.55 | 3,399.01 |
| 立即 purge | 76.09、95.86、92.94 | 92.94 / 95.86 | 1.28 | 1,517.45 | 3,171.39 |

候选峰值中位多 9,748,480 字节，约 11.12%；最大峰值为 100,515,072 字节。CPU 和尾延迟在这组样本中较低，不据三个配对样本断言显著性或因果。第一轮较低的候选峰值没有被挑选为结论，未追加重复负载。

本次控制组的新 `b77e9909…` 二进制已经实测资源，峰值中位为 87,705,600 字节，最高 91,097,088 字节。此前 `9332f290…` 的 84.73 MB 属于另一次测量，不沿用于这组对照，也不把两次差异归因于 Unicode 修正。

这些数字是 Linux 上 Rust 网关加 Bun 的无窗进程树 PSS，覆盖一个已安装夹具提供商和两个合成账号。Node 控制器、原生窗口和整个 Magpie 产品不在这个范围内。没有测 macOS/Windows，也没有据此认定全部插件兼容。正式计时在父代理确认的独占 slot 中执行；采样的 12 个应用 PID/出生身份均已退出，slot 随后释放。测量源码保持与准备阶段记录完全一致。

## 复现

需要 Linux、Python 3.12，以及此前按 B6 与 Unicode 修正试验构建的相同 Rust、Go 原版参考和 Bun。下面路径指向已有的隔离产物。[原已安装插件生成](../rust-installed-provider/README.md) · [Unicode 修正生成](../account-key-unicode/README.md)

```sh
repo="$PWD"
exp="$repo/build/lite/experiments/bun-allocator"
work=$(mktemp -d)
python3 -B "$exp/confirm.py" --bun /absolute/bun-1.4.2 --out "$work/native-options.json"
python3 -B "$exp/prepare.py" --repo "$repo" --go /absolute/magpie-b6 \
  --rust /absolute/magpie-rust-unicode --bun /absolute/bun-1.4.2 \
  --catalog /absolute/b6/catalog.json --host /absolute/b6/socket-host.js --out "$work/adapters"
python3 -B "$exp/check_guards.py"
for mode in control purge-zero; do
  python3 -B "$repo/build/lite/experiments/rust-installed-provider-index/run-contract.py" \
    --contract "$repo/build/lite/experiments/rust-installed-provider/provider_differential.py" \
    --launcher "$work/adapters/$mode/fixture-bun" rust --repo "$repo" \
    --binary /absolute/magpie-rust-unicode --bun /absolute/bun-1.4.2 \
    --catalog /absolute/b6/catalog.json --host /absolute/b6/socket-host.js \
    --reference "$repo/docs/benchmarks/2026-12-03-linux/rust-installed-provider/go-result.json" \
    --off-oracle --full-account-models --transport socket --out "$work/contract-$mode"
done
# 完整功能通过且其他本机浏览器/编译/负载结束后再采正式计时。
python3 -B "$exp/compare.py" --adapters "$work/adapters" --out "$work/paired" --trials 3
python3 -B "$exp/verify.py" "$work/paired" --adapters "$work/adapters" \
  --reference "$repo/docs/benchmarks/2026-12-03-linux/rust-installed-provider/go-result.json" \
  --out "$work/verified.json"
```

`audit-source.py /absolute/new-scan.json` 可单独进行同版本源码的只读网络扫描；它不是默认测试的一部分，也不会编译或执行下载的源码。`confirm.py` 是已存档空 VM 步骤的复现入口，原始执行脚本与扫描方法快照分别保留在证据目录。源码摘要、准备绑定及核验见 [checks.json](evidence/2026-12-03/checks.json)与 [SHA256SUMS](evidence/2026-12-03/SHA256SUMS)。
