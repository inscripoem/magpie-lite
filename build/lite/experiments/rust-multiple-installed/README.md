# 两个实际上游插件共用一个 Bun 宿主

此实验在已测的 Unicode 修正版 `b77e9909…` 上叠加受限 Rust 覆盖层。它把固定上游 `b6c843dbad7029f16d0d74a994b7c490b2299e10` 的 `internal/plugin/testdata/fake/index.js` 和 `internal/plugin/testdata/renew/index.js` 原样安装到两个版本化测试包，再与实际 B6 Go CLI 作功能差分。包名 `@fixture/opencode-{fake,renew}@1.2.3` 是离线测试包装，不代表公开 NPM 包。

FakeCo 的两个 API 账号与 RenewCo 的两个 OAuth 账号由同一个原始 Bun 宿主读取。公开模型、完整模型信封及顺序、账号目录、原版 ID/pin、跨提供商拒绝、模型刷新、真实厂商凭证和 SSE 均作差分。凭证只来自临时 `plugin-auth.json`；新 provider 覆盖层没有账号密钥或 OAuth token 常量。继承的非 installed 旧实验分支仍有与此夹具无关的合成 key 常量，没有用于这次测试。

RenewCo 特意声明 `https://renew.invalid/v1`，其实际 `auth.loader` 才提供环回 `baseURL`。Rust 调用真实 `load` RPC，再按 Go 的 loader 优先规则请求环回厂商。过期 OAuth 也由原始 Bun 的 `auth.refresh` 实现完成并写盘，没有模拟 RPC 答复或重写插件函数。透明观察器只用于功能记录，转发原始输入输出字节并记录实际 Bun PID；它不适合性能计时。

[功能证据与范围](../../../../docs/checks/2026-12-03/rust-multiple-installed/README.md)

## 重现

固定 Bun 1.4.2、Rust 1.100.1、Python 3.12、Linux 系统 json-c。`source` 指向按 [Unicode 修正实验](../account-key-unicode/README.md)生成的 B77 `candidate`，`b6` 指向原版与半关闭宿主快照。`go_bin` 是 [B6 构建脚本](../rust-installed-provider/build-go-b6.sh)产生的纯上游 binary。

```sh
exp="$PWD/build/lite/experiments/rust-multiple-installed"
python3 -B "$exp/apply.py" "$source" "$work/source"
MAGPIE_LITE_RUST_REPO="$PWD" "$rustc" --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/source/main.rs" -o "$work/magpie-rust"
MAGPIE_LITE_RUST_REPO="$PWD" "$rustc" --edition=2024 --test \
  "$work/source/main.rs" -o "$work/tests"
"$work/tests"

python3 -B "$exp/contract.py" go --binary "$go_bin" --bun "$bun" \
  --catalog "$b6/stock/catalog.json" --host "$b6/stock/host.js" --out "$work/go"
python3 -B "$exp/contract.py" red --binary "$b77_binary" --bun "$bun" \
  --catalog "$b6/stock/catalog.json" --host "$b6/stock/host.js" \
  --reference "$work/go" --out "$work/b77-red"
rust_sha=$(sha256sum "$work/magpie-rust" | cut -d ' ' -f 1)
python3 -B "$exp/contract.py" rust --binary "$work/magpie-rust" --binary-sha256 "$rust_sha" \
  --bun "$bun" --catalog "$b6/stock/catalog.json" --host "$b6/stock/host.js" \
  --reference "$work/go" --out "$work/framed"
python3 -B "$exp/contract.py" rust --binary "$work/magpie-rust" --binary-sha256 "$rust_sha" \
  --bun "$bun" --catalog "$b6/stock/catalog.json" --host "$b6/half-close/host.js" \
  --transport socket --reference "$work/go" --out "$work/socket"
```

所有命令顺序运行，使用新输出目录。`apply.py` 拒绝 B77 源清单、任意已锁生成源和四份继承的外部 include 输入漂移。二进制与源输入的独立复核使用 `verify.py --source "$work/source" --binary "$work/magpie-rust"`；存档功能记录使用 `verify.py --archive <证据目录>`。精确二进制摘要属于本次 Linux 构建，其他构建环境的摘要须重新记录。

## 当前范围

这仍是两个指定模块、四个指定账号槽位的离线夹具。默认 Go runtime、发布构建及历史实验没有改动。没有测这份新 binary 的内存、CPU 或启动；本次并未运行 30 并发，不能沿用 B77 旧资源数字。覆盖层目前每个请求都调用真实 `load`；原版 Go 在账号 sign-in 未变化时缓存 loader options。此处先验证账号与 token 状态语义，调用开销和具有正确失效语义的缓存尚需后续测量。

固定 B6 源码还显示一个尚未动态验证的兼容风险：Go 在 options 缓存命中时先用旧 `baseURL` 构造 URL，再交给 Bun；Bun 的 `fetchAs` 随后可能刷新 OAuth 并重建 loader，但仍使用已给定的 URL。当前 Rust 每次先 `load`，可能在形成 URL 前就完成刷新。若刷新同时改变 loader 的 `baseURL`，第一次请求的路由时机可能不同。这次原样 RenewCo 的 URL 恒定，green 没有覆盖此情形，不能把本候选描述为完整等价。[另一个实验的源码审计与待验证方案](../rust-loader-cache/README.md)

后续独立的[原样 Renew 拒绝实验](../../../../docs/checks/2026-12-03/rust-loader-cache-refusal/README.md)还已实际确认：同一 `3a09` 在真实续期被拒绝且厂商返回 401 时，未保存 Go 的登录 `lapsed` 状态，错误消息也缺少原版提供商/状态/code 前后缀。这里的既有 green 仅证明上方成功与 namespace 场景，不包括这条拒绝路径。修复在另一个新覆盖层进行，已测 binary 和原始记录没有改写。

仅实现裸 `/v1/models` 和本夹具请求的 Chat、账号与模型刷新入口。用户模型顺序、曝光上限、分页/查询参数路由、`kind`/`format`、ETag/wait、OAuth 登录流程、后台 keepalive、拒绝续期后的 lapsed 状态、其他插件/Pi 和完整迁移尚未完成。B6 裸模型列表的 `has_more` 固定为 false；first/last 取目录实际首尾，空列表省略边界键。其目录顺序来自 provider 添加顺序及模型源顺序，用户 ModelOrder 可再改变它；此夹具未实现那部分设置。空目录规则只做了依据固定 Go 源码的单元验证，没有声称实际双插件能产生空目录。

初版覆盖层曾遗漏模型信封三个字段，已保留真实 red 并修复。旧单插件差分只投影 `object/data`，还排序模型列表并忽略 `created`；它没有证明这些字段完全兼容。当前差分保留完整响应、原始顺序、`created` 与真实 ID/pin，只替换独立运行的环回厂商端口。续期的真实到期时间单独检查有效窗口，其余持久化凭证字段精确比较。
