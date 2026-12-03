# Rust 网关的三平台合成验收

运行 GitHub Actions 的 `Lite Rust native platform fixture`，选择 `profile=composed`。工作流在 Ubuntu、macOS 和 Windows 原生编译，沿用固定 Bun 1.4.2、Rust 1.100.1 和静态 json-c 0.18。默认 `transport` 仍可复测原来的传输组合。[手动工作流](../../../../.github/workflows/lite-rust-platform-fixture.yml)

`compose.py` 核对[已测账号与 Chat 组合](../../../../docs/benchmarks/2026-12-03-linux/rust-native-roster/persistence-paired/README.md)、共同的 Providers 源码，以及[三平台已通过的传输层](../../../../docs/checks/2026-12-03/rust-platform-47042817335.json)。它合并 Rust 原生平台适配，并使用锁定摘要的 `store.rs`。准备结果记录原组合二进制摘要、所有输入与生成源码摘要。原 Bun 宿主、Chat 聚合、账号选择和两种传输的测试沿用对应试验。

每个平台、每种传输各跑两组检查。原验收继续验证 300 ms 消费暂停下的截断、取消回收、恢复流、账号切换和正常退出。新增验收把两个正例与已存档的实际 Go 输出相比，另外验证四种非流式错误、默认会话选择和启用持久化后的重启、备份及覆盖。持久化场景使用隔离的 Go 格式合成记录，各次插件派发均由实际 Bun 和环回供应商验证。[原版与夹具的账号往返](../rust-account-selection/README.md)

- `composed` 还用相同的 Rust 和静态 json-c 编译账号存储探针。探针用临时合成文件验证跨进程互锁、持锁重读、原样备份、重启和损坏输入。Windows 另验字节 0 与相邻锁区的隔离，以及有读取者时的文件替换重试。结果写入 `account-locks.json`。[探针驱动](store-probe.rs) · [测试场景](store-probe.py)

`e7df3924e` 的 Ubuntu x86_64、macOS arm64 和 Windows x64 运行均通过。产物核验覆盖三份实际账号锁报告和十二份运行模式报告。Windows 实际执行了相邻字节锁与读取者占用目标文件时的替换重试。[原始产物核验](../../../../docs/checks/2026-12-03/rust-account-locks-47045635409.json) · [三平台运行](https://github.com/inscripoem/magpie-lite/actions/runs/47045635409)

## 复现

按[既有工作流](../../../../.github/workflows/lite-rust-platform-fixture.yml)的生成步骤创建 `$work/graceful-rust`、`$work/roster/gateway`、`$work/portable` 与 `$work/measured`。以下命令使用生成的目录。将 `$binary` 设置为本机编译输出，并在目标系统沿用工作流中的 json-c 链接参数。

```sh
exp="$PWD/build/lite/experiments"
compound="$exp/rust-portable-combined"
store_sha=0aecbfcddf791f7ccc90af8957b883317933e482ed1c9b45ec6443c25a69d822
python3 "$compound/compose.py" --base "$work/roster/gateway" --measured "$work/measured" \
  --portable "$work/portable" --store "$compound/store.rs" --store-sha256 "$store_sha" \
  --out "$work/compound"

# Linux 可沿用系统 json-c 0.18，其余平台使用工作流的静态链接参数。
MAGPIE_LITE_RUST_REPO="$PWD" rustc --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/compound/main.rs" -o "$binary"
reference="$PWD/docs/benchmarks/2026-12-03-linux/rust-native-roster/persistence-paired/chat-differential.json"
fixture=(--repo "$PWD" --binary "$binary" --bun "$bun_path" --catalog "$work/catalog.json")
python3 "$exp/rust-platform-fixture/smoke.py" "${fixture[@]}" --out "$work/transport-socket"
python3 "$exp/rust-platform-fixture/smoke.py" "${fixture[@]}" --out "$work/transport-framed" --framed
python3 "$compound/smoke.py" "${fixture[@]}" --go-reference "$reference" --out "$work/compound-socket"
python3 "$compound/smoke.py" "${fixture[@]}" --go-reference "$reference" --out "$work/compound-framed" --framed
```

Linux x86_64 的四组本地验收全部通过，构建使用系统 json-c 0.18，四份原始报告记录同一二进制 SHA-256 `5f27801230a767113cdb4114ec689616e5161b401ee0329ccef19e9a8e27d27a`。该验收范围为本机进程、隔离 API 和文件契约。实际窗口、30 并发资源预算及全量双向迁移分别验收。[Linux 原始数据与校验](../../../../docs/checks/2026-12-03/rust-portable-combined-linux)
