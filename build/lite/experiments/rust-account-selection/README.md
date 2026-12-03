# Rust Providers 试验的账号切换持久化

在 Linux amd64 上用同一临时配置验证两种迁移方向。Go 的 `/api/login/switch` 将三号账号设为优先账号。Rust 启动后读取并用三号凭证发送请求，再经 `/api/login/switch` 将二号设为优先账号。Rust 和 Go 分别重启后均读取二号并使用其凭证。每次路由检查都验证真实 Bun 插件的约 4 MiB SSE 正文和结束事件。名册载入两个合成插件的四个 API 账号，路由验证使用 `fakeco`，请求逐条运行。[原始结果](../../../../docs/benchmarks/2026-12-03-linux/rust-plugin-gateway/accounts/result.json)

Go 把普通插件的优先账号存为 `logins.json` 中同 `agent` 的 `first`，用 `home` 对应 Bun 的账号槽。切换会重新启用原本优先的账号。新优先账号的保存开关照旧，读出时视为可用。Rust 在启动与切换时核对已由 Go 写入的账号和 Bun 名册，每条请求直接读取进程内的选择。该实验通过 `MAGPIE_LITE_RUST_PERSIST_ACCOUNTS=1` 显式开启，只接受带认证的合成环境。它覆盖两边依次退出、启动和回迁；外部切换的即时重载、真实 OAuth 或原生凭证、通用账号写入、其他操作系统和该功能的 30 并发开支均需单独验证。[Go 账号选择](../../../../internal/provider/side_logins.go#L237) [插件账号与凭证来源](../../../../internal/provider/plugin_accounts.go#L209)

## 锁与写入

两边在 Linux 上使用同一个 `logins.json.lock` 文件和 `flock`。Rust 在持锁后读最新文件，保留完整的上一代为 `logins.json.bak`，再同步同目录的 `0600` 临时文件并通过重命名替换，锁持有到进程内选择更新。验证在另一个进程持有文件锁时替换了磁盘版本，并检查了释放锁后写入基于新内容。Rust 只编辑所选提供商的 `first` 和需要变更的 `on` 字段，逐字节保留其他字段。往返核对了稳定账号 ID、Go 已保存的设置、插件配置和 plugin-auth 文件。Go 正常写入时仍按自己的类型重新序列化数据。[Go 文件锁](../../../../internal/filelock/filelock.go#L25) [Linux 锁实现](../../../../internal/filelock/lock_unix.go#L13) [Go 登录文件备份](../../../../internal/provider/logins.go#L363) [Go 原子替换](../../../../internal/steady/steady.go#L151)

Go 等待 10 秒后可以继续无锁写入，Rust 试验遇到锁超时会拒绝这次切换。Go 支持从上一代备份恢复、保留损坏的文件、写入符号链接的目标和清理旧临时文件。Rust 试验要求可读的常规文件和已持久化的槽，遇到无效数据或符号链接会拒绝写入，备份用来留存上一代。临时文件同步与两次重命名提供各自的替换边界。断电恢复需要单独验证。[Go 恢复路径](../../../../internal/lastgood/lastgood.go#L81) [Go 私有文件写入](../../../../internal/provider/logins.go#L408)

## 复现

在仓库根目录运行。需 Python 3.12、Rust 1.100.1、系统 `libjson-c` 链接库、Bun 1.4.2 和具备 `magpie web` 的本地 Go 对照。实测对照使用 Go 1.26.8 的标准打包无窗 CLI，SHA-256 是 `74eff5a7984c89b8858e84a998a5d3a202cba3478c54c10b8fd2d4e90d4faa44`。可复用同一个对照，也可按对应命令构建。[Go 对照构建](../bun-catalog-index/README.md#在当前-go-网关上复测)

```sh
repo="$PWD"
work=$(mktemp -d)
experiments="$repo/build/lite/experiments"
bun_path=/absolute/bun
go_control=/absolute/magpie

python3 "$experiments/plugin-socket-transport/prepare_socket.py" "$repo" "$work/host-socket"
python3 "$experiments/rust-plugin-gateway/prepare-socket.py" \
  "$work/host-socket/source/internal/plugin/host.js" "$work/socket-src"
python3 "$experiments/plugin-socket-transport/prepare_socket.py" \
  "$repo" "$work/host-fixed" --graceful-errors
python3 "$experiments/rust-plugin-gateway/prepare-half-close.py" "$work/socket-src" \
  "$work/host-fixed/source/internal/plugin/host.js" "$work/half-close-src"
python3 "$experiments/rust-native-roster/prepare.py" \
  "$repo" "$work/half-close-src" "$work/roster" --shortspan
python3 "$experiments/rust-account-selection/prepare.py" "$work/roster/gateway" "$work/accounts-src"

cmp "$work/accounts-src/source-hashes.json" \
  "$repo/docs/benchmarks/2026-12-03-linux/rust-plugin-gateway/accounts/source-hashes.json"
gzip -dc internal/catalog/bundled/api.json.gz > "$work/catalog.json"
MAGPIE_LITE_RUST_REPO="$repo" rustc --edition=2024 -C opt-level=2 -C codegen-units=1 \
  -C strip=symbols "$work/accounts-src/main.rs" -o "$work/account-gateway"
python3 "$experiments/rust-account-selection/prove.py" \
  --go "$go_control" --rust "$work/account-gateway" --bun "$bun_path" \
  --catalog "$work/catalog.json" --out "$work/account-proof/result.json"
```

`prepare.py` 核对七个生成的名册输入。`prove.py` 从脚本所在的 checkout 加载夹具，`MAGPIE_LITE_REPO` 可以指定同版本的另一份 checkout。两套程序只使用新建的临时配置和环回供应商。Go 偶发的外部服务探测由本地模拟代理拒绝。无需 Xvfb 或真实账号。[输入和生成文件 SHA-256](../../../../docs/benchmarks/2026-12-03-linux/rust-plugin-gateway/accounts/source-hashes.json)
