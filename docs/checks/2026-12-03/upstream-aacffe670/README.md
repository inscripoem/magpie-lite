# 上游 aacffe670 的静态跟进盘点

本次使用 Lite `f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0`，上游锁仍为 `18ce2cf158a380e46b0d6f941343f9bf4b4901fb`。先确认已有 ref 与网络，再实际执行 `git fetch --no-tags upstream main`，取得 `aacffe670990772e0373f37ab3cb0e19df685fc8`，上游提交时间为 2026-12-03 18:17:27 +08:00。父任务随后仅修改 README 的 `387780655` 未用于重做候选。完整输入见 [audit-inputs.json](audit-inputs.json)，[fetch 原始输出](fetch.log)。

这份记录证明变更范围、Git 候选和补丁上下文。合并无冲突、摘要扫描或补丁能套用，均不证明候选的功能、插件、认证、同步或资源占用已兼容。没有改兼容锁、默认运行时或正式源码，没有提交、推送或运行本地测试套件。

## 候选与差分

`merge-tree` 无冲突，候选树为 **`dcf7117cb0030184fff35c359f2bb70d77789f74`**。[试合并原始报告](merge-trial.json) · [逐项清单](change-inventory.json)

| 比较 | 契约文件 | 其他文件 |
| --- | ---: | ---: |
| 已审 fae42d47866a → aacffe670 | 148 | 128 |
| 兼容锁 18ce2cf1 → aacffe670 | 219 | 188 |
| Lite f4fe9511b → 合并候选 | 219 | 188 |
| Lite f4fe9511b → 纯上游 aacffe670 | 222 | 1126 |

fae42d4 之后共 60 个提交、276 个路径。最后一行还包括 Lite 自己的文档、验证工具和实验文件，不表示上游新改了这些文件。[完整提交序列](commits-since-fae.tsv) · [fae 后文件变化](changes-since-fae.tsv) · [锁版本到最新](changes-from-pin.json)

两侧都改过 `.github/workflows/test.yml`、`docs/subsystems/gui-shell.md`、`docs/subsystems/provider-plugins.md`、`internal/gateway/gateway.go`、`internal/gui/app.go`、`internal/plugin/host.go`。其中前三项也应复核合并后的 CI/文档语义。

六项既有审查例外中，`lightweight.go`、`lightweight_rule.go`、`minimised_windows.go` 在候选中仍精确匹配原摘要。以下三项保留了 Lite 的修改，但候选摘要已经不同，需逐项重审，不能整体刷新锁。[候选相对纯上游的实际差异](lite-runtime-residual.diff)

| 文件 | 保留的 Lite 行为 | 新上游叠加点与待验收内容 |
| --- | --- | --- |
| `internal/plugin/host.go` | 已解码 chunk 不重复保留 base64 字符串 | 启动时 `noteLoaded`；重新验证流控、取消、故障及宿主重启 |
| `internal/gateway/gateway.go` | 最近请求与归档副本释放延迟遮盖闭包 | 新账号/代理路由、agent 识别与请求行为；重新验证导出与归档正文 |
| `internal/gui/app.go` | Linux/Windows 启动窗口与托盘 readiness 策略 | 新 applog 启动、致命错误与退出标记；需要真实平台窗口测试 |

三个新候选 SHA-256 和原审查 SHA 均在 `merge-trial.json`，本次未更新任何例外。

## 插件与认证的具体风险

[插件差异](plugin-contract-changes.diff) · [认证及路由差异](auth-routing-changes.diff) · [有关测试符号](focused-test-symbols.txt)

- `internal/plugin/host.js`、`providers.go`、`internal/provider/plugin_usage.go` 新增 `usage` 的 `asked` 参数，并把用户刷新与后台读取区分开。新增 `magpie.askedOnlySearches` 能力位，`gateway/search.go` 仅在 Settings 明确指定时才以 asked-only 插件给其他模型搜索。Rust 管理层需要保留这些选项及用户触发语义。相关提交为 `da8ccee2d`、`93c365b82`，需验 `TestAskedOnlyPluginSearchesOnlyWhenNamed` 及真实 hook 参数。
- `internal/plugin/providers.go`、`store.go` 新增目录保留与 `provKeptAt`，宿主重启期间保留最新有效模型列表，取其他进程更新的列表时检查时间及可读性，已移除/关闭插件仍应立即消失。`c369c70d0` 的三项 `TestReload*` 需要运行；Rust 的 provider 索引不能继续只假定重启后磁盘缓存总是最新。
- 新增 `internal/plugin/lastloaded.go` 的 `plugin-loaded.json`，以 `plugins.json` 摘要判定缓存是否仍有效。`0835404cb` 让 CLI `plugin list` 读取缓存，不额外启动宿主或刷新凭据。需要验证未知/损坏/过期缓存与第一次加载；这是本地缓存，不是新的备份 wire 协议。
- `host.js` 的 `auth.set` 保存失败现在发 error log 并重新抛出，不能把刷新成功等同于凭据已落盘。`257217202` 对应 `TestFailedAuthSetIsLogged`，Windows 文件占用/rename 失败尤其应复验。
- `internal/cli/plugins_cli.go`、`provider/pluginsignin.go`、`proc/browser.go` 新增 `login --account`、`--no-open` 和 `BROWSER`，重新登录经过账号自己的代理，登录到了其他账号会提示。浏览器参数以 URL scheme 阻挡 switch 注入。涉及 `5401e163b`、`fe40b803d`、`7ced5776b`，应跑账号选择、代理、空/错误账号及参数安全的原生测试。
- `internal/access/accounts.go` 的 `BeforeAgent` 区分 key/group 权限与 agent 账号偏好；`KeyHeld`、`gateway/quotas_scope.go`、模型和用量读接口随之改变。`bc2e030df` 对应 `TestAgentAccountsDoNotHoldGatewayKey`；仅转发模型请求不能覆盖这些管理 API 的权限语义。
- `provider/codex_request.go` 在 Settings 未指定客户端时保留 Codex 自己的 originator/User-Agent；`claude_auth.go` 细分失效、401、403 及暂时网络失败。涉及 `324354d62`、`5a1a6d7b6`；应验 `TestCodexSignKeepsTheClientsName`、`TestClaudeCodeSignInLostByKind`，不能用旧客户端标头和统一重试替代。
- `gateway/anthropic.go`、`ir.go` 新增私有 `magpie_estimated` / `magpie_deferred` 用量标记，告诉客户端的上下文数与记账数分离。`a7abdae75` 对应 `plugin_told_usage_test.go`，需同时验普通与 SSE、缓存 token、归档及跨机用量统计。还有 no-reply 路径、回退、系统消息适配、循环终止等网关变化，不能由传输补丁的套用结果覆盖。

## 同步与持久化

fae42d4 → latest 没有修改 `internal/backup` 或 `internal/davsync` 的文件，未观察到新的 bundle wire 版本改动。锁 18ce2cf1 → latest 的 `davsync.go` 仍含此前已审上游的 saved-proxy 恢复变化，完整差异留在 [sync-changes-from-pin.diff](sync-changes-from-pin.diff)。这不是旧锁可以直接接受新数据的保证。

`settings.Settings` 与 `settingsapi.Merge` 新增持久字段 `cardHide`，省略该键时保留原值，保存时只接受 pace/whole/cost。`ccaea9bef` 的设置测试以及该字段的双向备份/部分同步仍需候选验收。`AgentContexts` 的运行语义、带 UTF-8 BOM 的代理/agent TOML 读取也改变；需要检查 `internal/edit/toml_without.go`、`library/agent_files.go`、`plugin/registry.go`、`provider/codex_store.go` 及对应 BOM 用例。Library 往返测试不能自动覆盖这些新增设置、认证状态或全部插件数据。

## 前端视觉锚点

[静态锚点与段落摘要](visual-anchors.json) 中，4 个动态效果变换锚点和 3 个遮盖演示锚点都匹配且仅匹配一次。`sessIndexHero` 的完整绘图实现和会话索引 CSS 在 pin、fae、latest 与候选中均保持相同 SHA-256，当前双栏、窄屏静态点阵及基础过渡策略的锚点仍可定位。本次只做源码扫描，没有运行打包器或浏览器。

上游新增 `hermesrows.js`、`keyline.js`、`ownline.js`、`picknotes.js`。现有资产遍历会保留这些脚本。它们与 account/key 菜单、新设置、模型 picker 等新行为一起，需要在候选上重新运行两引擎、五语言、宽窄屏及原版/Lite 对照；锁版本的 138 项记录不能当作该候选已通过。上游也优化了 routing 的逐帧布局读取、usage 增量 feed 和空闲 session projection，之后资源对照应使用同一新候选基线再测。

## 传输补丁上下文检查

[完整记录](transport-apply.json) 冻结 Lite 提交中的三个 patch SHA-256，建立独立 `--no-checkout` worktree，将索引设为上述候选树，仅检出 `host.go` / `host.js`。`git write-tree` 确认索引树正是 `dcf7117cb…`。按 transport → carrier → half-close 顺序，`git apply --check` 与实际套用三次均成功。自己的 worktree 已删除；主工作树、索引与分支未由该检查改写。

**原始严格 source guards 已不匹配该候选。** 旧 `prepare.py` 的基线 SHA 校验仍应拒绝这些输入。此处仅说明 patch 上下文可套用，必须逐项审查新源码、认证/usage 选项和流控后才能决定重制 source lock。没有执行候选传输的编译、流、截断、取消、代理或插件生态测试。`transport-result.diff` 只展示原有 host 文件的结果；新增 helper 的阶段摘要由 `transport-apply.json` 记录，完整内容可由冻结的 patch 重放。

首次导出误用了 `internal/plugin` 整个目录的 pathspec，未物化的文件被 Git 记录成工作区删除，产生了无效的 1,793,129-byte diff。现已使用 [冻结输入重放脚本](recheck-transport-export.py)，在两个新建的独立 partial worktree 中重放相同候选和三份 patch，严格只对 `internal/plugin/host.go`、`internal/plugin/host.js` 执行 diff。修正后的文件为 **17,263 bytes**，只有这两个路径，没有删除文件的伪差异；两次导出逐字节相同，SHA-256 为 `c43cd020e779e72a906f2f7c1980e89ad92d16c9dfdeb5c5c9cf37bd1b73e2d0`。

[导出修正与摘要核验](transport-export-recheck.json) 保留旧无效导出的大小与摘要。原 `transport-apply.json` 的两份 base guard 实际摘要、三个阶段的状态及全部输出文件摘要均与两次重放完全一致，没有混入未物化文件；候选索引在 patch 前后都仍为 `dcf7117cb…`。严格 guard 的结果继续为 false，没有因此放宽或更新源码锁。两个重放 worktree 均已清理。

可以从修正后的记录重新生成同一 diff，输出目录必须尚不存在：

```sh
transport_audit=docs/checks/2026-12-03/upstream-aacffe670
transport_recheck=$(mktemp -d)
python3 -B "$transport_audit/recheck-transport-export.py" \
  --repo "$PWD" --record "$transport_audit/transport-apply.json" \
  --out "$transport_recheck/replay"
```

## 候选验收边界

父任务已按同一 Lite/upstream/tree 组合启动 Library 双向迁移与同步 run `47086243907`，以及 macOS/Windows 原生窗口 run `47086243929`。实际结果另外保存，不能从此静态盘点推断。候选完整插件/API 回归、两引擎五语言 GUI、Linux 原生窗口、真实供应商隔离账号、同步新增字段及 30 并发资源配对仍需逐项完成。当前兼容锁继续保持 18ce2cf1。

## 后续实际运行的独立核验

以下结果均已核对实际 artifact、source/tree、原始 Go JSON 的 run/pass/fail/skip，下载的 artifact 大小、SHA-256 与 ZIP CRC 均符合 GitHub 元数据。原始 payload 与各文件摘要保存在本目录对应子目录。

| 运行 | 实际结果 | 具体边界 |
| --- | --- | --- |
| [Library 47086243907](library-trial-47086243907.json) | 10 个 CLI 迁移/同步场景；17 个 Go 顶层测试及 8 子项，共 25 pass 事件；4 packages；0 fail/skip | Linux 上运行旧 v1 reader、aac 上游与候选三份实际 headless 二进制，使用本地 WebDAV/S3/GitHub 夹具。没有 Bun 插件宿主测试 |
| [Native 47086243929](native-trial-47086243929.json) | macOS 5 顶层、Windows 2 顶层及 5 子项；所有 12 事件 pass，0 fail/skip | 同一候选树的 AppKit/WKWebView 与 WebView2 窗口生命周期、重启/最小化及插件文件加载夹具。没有 Linux native 或完整页面视觉验收 |
| [Behavior 47088209099](behavior-trial-47088209099.json) | 11 个指定顶层均有 run 和 pass，另有 4 子项；5 packages；0 fail/skip；Go 1.26.8 / Bun 1.4.2 | 覆盖 asked-only、auth.set 失败日志、模型缓存重列、网关账号权限、cardHide 保存与 Merge。工作流/helper 来自 `1ca6e3dfb`，被测试源码仍是 f4fe9511b + aacffe670 / dcf7117cb |

这些运行增加了针对候选的行为证据，未改变前述静态审查结论。CLI 再登录/LastLoaded、Codex/Claude 认证、usage asked/told 记账、cardHide 的迁移往返、完整两引擎五语言 GUI、严格传输 source lock 及流/取消、真实供应商和资源目标仍须分别验收。没有把候选称为已完全兼容，也没有提升兼容锁。
