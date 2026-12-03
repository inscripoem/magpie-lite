# 已安装插件、模型刷新和原版账号 pin

这个 Linux 实验把 Rust 网关连接到固定上游 `b6c843dbad7029f16d0d74a994b7c490b2299e10` 的实际 Bun 插件宿主。夹具把原版 FakeCo 插件原样装入版本化 NPM 包，只声明 `exports["./server"].import`。Bun 负责入口解析、模型钩子和厂商请求。Rust 维护一次有效的模型快照，并通过上游 `providers` RPC 显式刷新。实验使用两个合成账号和环回厂商。[功能和资源实测](../../../../docs/benchmarks/2026-12-03-linux/rust-installed-provider/README.md)

公开模型目录及账号目录的 `models=full` 从实际 Bun 模型字段生成。请求将公开模型别名转换成厂商模型，响应恢复公开模型名。账号目录与 `X-Magpie-Account` 使用上游公开 ID，保留原版完整 pin 和裸 ID。原版账号文件仍决定当前账号和启用状态。测试直接复制 Go 写出的文件，验证启动读取和同进程的外部原子替换。数据和服务均在临时目录与 `127.0.0.1` 中。

## 复现

使用 Go 1.26.8、Rust 1.100.1、Bun 1.4.2、Python 3.12 和系统 json-c 0.18。先按[账号与 Chat 组合](../rust-native-roster/README.md#带账号持久化与-chat-契约的候选)生成 `$work/combined-src`。在同一个 `$work` 中继续，`bun_path` 和 `go_bin` 指向实际可执行文件。

```sh
repo=$(git rev-parse --show-toplevel)
exp="$repo/build/lite/experiments/rust-installed-provider"
git -C "$repo" fetch --no-tags upstream b6c843dbad7029f16d0d74a994b7c490b2299e10
python3 "$exp/snapshot-b6.py" "$repo" "$work/b6"
python3 "$exp/prepare-catalog.py" "$work/combined-src" "$work/b6/stock" "$work/catalog-src" \
  --b6-socket-host "$work/b6/half-close/host.js"
python3 "$exp/prepare-metadata.py" "$work/catalog-src" "$work/metadata-src"
python3 "$exp/apply-pins.py" "$work/metadata-src" "$work/provider-src" \
  --expected-manifest 0e14bf233d764a5ed4e69df420e66c16947ea46f1a07a9ce7b2026ded54df0df
MAGPIE_LITE_RUST_REPO="$repo" rustc --edition=2024 -C opt-level=2 -C codegen-units=1 \
  -C strip=symbols "$work/provider-src/main.rs" -o "$work/magpie-rust"
MAGPIE_LITE_RUST_REPO="$repo" rustc --edition=2024 --test \
  "$work/provider-src/main.rs" -o "$work/provider-tests"
"$work/provider-tests"
bash "$exp/build-go-b6.sh" "$repo" "$go_bin" "$work/magpie-go"

python3 -B "$exp/provider_differential.py" go --repo "$repo" --binary "$work/magpie-go" \
  --bun "$bun_path" --off-oracle --full-account-models --out "$work/go-proof"
python3 -B "$exp/provider_differential.py" rust --repo "$repo" --binary "$work/magpie-rust" \
  --bun "$bun_path" --catalog "$work/b6/stock/catalog.json" --host "$work/b6/stock/host.js" \
  --reference "$work/go-proof/result.json" --off-oracle --full-account-models --out "$work/rust-framed"
python3 -B "$exp/provider_differential.py" rust --repo "$repo" --binary "$work/magpie-rust" \
  --bun "$bun_path" --catalog "$work/b6/stock/catalog.json" --host "$work/b6/half-close/host.js" \
  --reference "$work/go-proof/result.json" --off-oracle --full-account-models \
  --transport socket --out "$work/rust-socket"
```

准备程序逐项核对输入和输出的摘要，存档包括实际的 Go 与 Rust 构建摘要。`build-go-b6.sh` 是 Linux 的纯上游无窗 CLI 构建入口，使用已缓存的 Go 模块。新环境可先在该版本的隔离源码中运行 `go mod download` 准备缓存。测试的 Go 对照使用原版分帧宿主。

## 原版 ID 和迁移验证

上游 `AccountIDs()` 对普通插件使用裸提供商 ID 查询 `LoginID`。当磁盘中只有 `agent=plugin:<id>` 时，公开 ID 是 `SHA256("magpie login\n" + provider + "\n" + accountKey(user))` 的前八字节十六进制。磁盘行的 ID 属于另一个命名空间。若已有裸提供商的同名记录，上游取首条匹配记录的非空 ID。Rust 按同样规则读取，账号文件中的原 ID 和未知字段继续保留。[原版公开账号 ID](https://github.com/yetone/magpie/blob/b6c843dbad7029f16d0d74a994b7c490b2299e10/internal/provider/account_models.go#L247) · [原版回退算法](https://github.com/yetone/magpie/blob/b6c843dbad7029f16d0d74a994b7c490b2299e10/internal/provider/logins.go#L193)

差分首先逐字比较 Go 和 Rust 的原始公开 ID 与 pin，然后用这些 pin 发真实请求。它另外核对模型字段、厂商收到的账号、厂商模型 ID、账号模型范围、错误正文和 SSE。五个单元用例覆盖哈希边界、两个已知原版 ID、旧记录优先级和流中模型名的局部替换。已记录修复前因 ID 不同而失败的实际网关运行。

## 30 并发资源

```sh
rust_sha=$(sha256sum "$work/magpie-rust" | cut -d ' ' -f 1)
python3 -B "$exp/compare.py" --repo "$repo" --contract "$exp/provider_differential.py" \
  --reference "$work/go-proof/result.json" --go "$work/magpie-go" --rust "$work/magpie-rust" \
  --rust-sha256 "$rust_sha" --bun "$bun_path" --catalog "$work/b6/stock/catalog.json" \
  --host "$work/b6/half-close/host.js" --trials 3 --out "$work/provider-load"
```

每个模式启动实际网关和 Bun 子进程，使用原版两个账号 ID 各固定 15 条请求。每条流的文本为 4 MiB，每读 16 KiB 暂停 5 ms。工具核验每个 SSE 事件、文本摘要、一次结束事件和实际厂商请求账本。样本记录整进程树 PSS、RSS、CPU 和请求延迟。此负载使用一个已安装插件，资源口径为 Linux 无窗口进程。

这份候选的入口明确受 `MAGPIE_LITE_RUST_PROVIDER_COMPAT=1` 和合成夹具限制。它的当前验证范围包括这个已安装包、两个普通 API 账号、Chat、模型与账号公开接口。其他插件、完整管理 API、OAuth、用户模型价格和设置、其他协议、同步及可见桌面的验收仍需在正式候选上完成。默认构建继续由仓库的 Go 入口产生。
