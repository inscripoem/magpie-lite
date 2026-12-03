# 被拒绝 OAuth 登录状态与 Chat 错误的受限覆盖层

新候选 `4896d6059449cc32aaae576a760b8f2436b51e7d9522b2af66f8f7868c593e85`（1,580,152B）修复了原样 RenewCo 拒绝实验里两项已确认的差异：原版登录文件的 `lapsed` 标记，以及保留 JSON 错误结构时的 provider/HTTP/code 消息修饰。它从已测 `3a09` 的21个锁定输入生成新目录，完全保留 B6 两个插件、宿主、preload/Pi 与两种传输，不改默认 runtime。[红绿与回归证据](../../../../../docs/checks/2026-12-03/rust-rejected-signin/README.md)

真实 `signIn:expired/renewed` 通知按 provider+原账号槽位收集，最多保留四个槽位的最新状态。Bun reader 不做磁盘 I/O；实际 RPC 完成或公开回复头处理时，调用线程先写通知状态，再处理回复的明确 sign-in 头与成功状态。`auth.again` 本身不冒充 `renewed`。状态写入沿用现有私有文件锁、备份与原子替换，定位 `agent=plugin:<id>`/`home=<slot>` 的原始 Go 行，只增删 `lapsed` 字节跨度。ID、user、seen、on、未知字段及未来数字保持原值，成功响应可清除该账号的标记。公开账号读取接受这个原版已知状态。

本夹具的 JSON authentication401 先完整接收最多1MiB错误体，再保留 vendor 状态、type/code/未知字段和原始字节，只替换 `error.message`。做法依据固定 Go `kept_error.go`/`upstream_said.go`。HTTP错误体可以通过分帧或既有套接字 carrier 收取；成功流仍走原路径，不新增聚合。当前实测的拒绝用的是原版分帧宿主，完整成功回归另外通过两种 carrier。

## 重现

```sh
exp="$PWD/build/lite/experiments/rust-loader-cache/rejected-signin"
python3 -B "$exp/apply.py" "$measured_3a09_source" "$work/source"
MAGPIE_LITE_RUST_REPO="$PWD" "$rustc" --edition=2024 -C opt-level=2 \
  -C codegen-units=1 -C strip=symbols "$work/source/main.rs" -o "$work/candidate"
MAGPIE_LITE_RUST_REPO="$PWD" "$rustc" --edition=2024 --test \
  "$work/source/main.rs" -o "$work/tests"
"$work/tests"
candidate_sha=$(sha256sum "$work/candidate" | cut -d ' ' -f 1)
python3 -B "$exp/fixed_failure.py" --binary-sha256 "$candidate_sha" \
  --binary "$work/candidate" --bun "$bun" --catalog "$b6/stock/catalog.json" \
  --host "$b6/stock/host.js" --reference "$original_go_refusal" --out "$work/refusal-green"
```

`fixed_failure.py` 复用已封存的原始拒绝案例，只换显式 candidate binary pin；模块、凭据、请求、Go原始登录输入和原断言不变，再追加完整401/模型/账号/最终登录字段差分。完整双插件成功回归使用[原合同工具](../../rust-multiple-installed/contract.py)与同一新 binary，顺序跑 framed/socket。独立重算见 `verify.py`。

首次 source-v1 编译成功，但未知字段保留测试发现原始 JSON 对象起始空白未跳过，9项有1项失败；没有启动该版本 runtime。一行游标修正后的 source-v2 九项全过，真实拒绝和两种成功合同均过。一次 driver 参数缩写工具错误也单列保留，没有当成功或功能red。

## 能力边界

这份候选仍限 Linux、两份模块、四个账号槽位和本实验 Chat/目录路径。没有新增 loader cache、动态baseURL探针、后台keepalive或通用插件热重载。通知只在实际 RPC/回复处理边界落盘；独立的空闲后台通知尚无写入调度，不能声称已实现完整通知生态。

本次只证明真实 `r-gone`/authentication401 和原成功合同；通用 model-only401分类、插件建议分行、too-long重写、其他协议/错误形状、并发跨进程状态竞争和失败写盘恢复尚未完整移植。现有选择器的其他受限状态规则也仍在。错误体聚合有1MiB上限，不能据此声明完整大错误响应兼容。

新 binary 的内存、CPU、延迟、启动和30并发均未测，不能沿用 `3a09` 或 B77 的数字。这里没有把修好这一条拒绝路径描述为完整 Magpie 插件生态兼容。
