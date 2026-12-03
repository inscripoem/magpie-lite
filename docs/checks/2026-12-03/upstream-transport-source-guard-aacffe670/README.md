# AAC 候选传输 source guard 重制方案

**当前结论：可以继续隔离试验，尚不能接受新的正式 source lock。** 本目录只准备固定候选的文件级 guard、测试清单与反假阳性门。未运行 Go、Bun、真实 carrier 或大型构建；没有修改生产源码、原两份传输 source lock、默认 runtime 或兼容锁。补丁能套用、摘要吻合、函数文本没变，都不能替代行为验证。

## 固定输入与两层 guard

| 输入 | 固定值 |
| --- | --- |
| Lite base / 三份补丁来源 | `f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0` |
| 上游 | `aacffe670990772e0373f37ab3cb0e19df685fc8` |
| 完整候选树 | `dcf7117cb0030184fff35c359f2bb70d77789f74` |
| 当前兼容锁 | 仍为 `18ce2cf1`，不在本方案升级 |
| 试验工具版本 | Go `1.26.8`、Bun `1.4.2`，禁止自动换工具链 |

[独立 proposal guard](source-lock.proposal.json) 保存完整 SHA 和输出阶段，现有正式 guard 继续保留。**第一层**是 `plugin-body-transport/source-sha256.json` 的原始 host 输入；**第二层**是 `plugin-socket-transport/source-sha256.json` 的 carrier 输入、输出、half-close 输出以及 helper 输入。不能只替换第一层摘要，也不能把 `check_trial.py` 的退出码 0 当作 guard 通过：它会输出摘要差异，但不会因差异退出失败。

| 阶段 | host.go SHA-256 | host.js SHA-256 |
| --- | --- | --- |
| 原正式输入 | `56b77bff4cbc9558ee9a3306dd820b93f27e1006ff2314f9c7be336eac54bc39` | `4c085e3d048aec12e2355ab3ef209105d11fd77cd87eb10297b5663e3e0d2420` |
| 本次候选原始输入 | `0dacfaed216a683900582e29d4c6d16cc04b581443b3d7cbe90ef11046f470e5` | `5c77d8027b10f289931252f30e495766d7d0a5b2f904f05da79e0db0a5470bf2` |
| transport 后 | `da6c70626e08b0cff10a49f841b2456de4f74153b844b170a65aac40712320f6` | `ccdd10bb3e1d56b8dc1a0b2994440a4657496dbc073890adf919fe1b6a4c530b` |
| carrier 后 | 同上 | `2618e4c9a5dbcbf792266ccf9126c90f85cbaeb3e01afd9fd610fdc93f2fd3d3` |
| half-close 后 | 同上 | `817579db2b450b4ec34133df8ea1126c3567a21cf7e3133d49f6bbac5ad5390f` |

必须依次使用原封存的 `transport.patch` → `carrier.patch` → `half-close.patch`，SHA 分别为 `009b3ad3…`、`f2893efc…`、`4b51f45e…`。完整摘要在 proposal guard。新增 `native_upload_probe.go` 每一阶段也严格核对，不能只锁两个 host 文件。`helpers.patch` 是另外一份测试工具补丁，单独冻结输入与输出，不混入三份运行时代码补丁。

[check-sources.py](check-sources.py) 只从上述不可变 Git 对象取文件，在仓库之外生成文本试验；不创建 worktree、不写 index。它逐阶段验证完整摘要，并确认 6 个 Go 函数、10 个 JS 函数的完整文本保持原候选字节。新目录中的 proposal guard 只用于独立试验，未成为任何现有构建的输入。

```bash
proposal=docs/checks/2026-12-03/upstream-transport-source-guard-aacffe670
python -B "$proposal/check-sources.py" --repo . --out /tmp/magpie-aac-transport-source
```

将来 CI 必须先解析两个固定 commit、重新计算并严格核对候选树，建立**干净的完整候选 checkout**，再加 `--candidate-root "$candidate"`。准备器会拒绝其他树或脏 checkout，只有此时才生成指向该候选的 Go overlay 与 helper 的 `checkout-path.txt`。不从当前 HEAD 猜被测源码，也不使用稀疏工作树的缺失文件差异。导出 diff 只限 `host.go` / `host.js`；新 helper 单独保存。

## 必须逐项审查的契约

固定源码：[host.go](https://github.com/yetone/magpie/blob/aacffe670990772e0373f37ab3cb0e19df685fc8/internal/plugin/host.go)、[host.js](https://github.com/yetone/magpie/blob/aacffe670990772e0373f37ab3cb0e19df685fc8/internal/plugin/host.js)、[providers.go](https://github.com/yetone/magpie/blob/aacffe670990772e0373f37ab3cb0e19df685fc8/internal/plugin/providers.go)。Lite 候选另外保留 `call.push` 解码后清空 base64 `Data` 的优化；本轮不能复活第二份排队正文。

| 代码路径 | 审查与行为要求 |
| --- | --- |
| `dispatch(auth)` → `addedOrRemoved` / `savedAgain` | 新增账号只显式 ask 对应 provider；退出账号不刷新其他账号；已有账号重新保存不触发重列风暴，最后一次列表失败时仍可恢复。carrier 的 per-call 事件不能吞掉 ID=0 的 auth/log/signIn 通知 |
| `RestartFor` → `forgetListing` / `listScope` | 安装、更新、移除只重列指定 spec 及之前由其服务的 provider；`Restart()` 仍表示全部；`only: []` 与 null 不能混淆。旧宿主在途回复完成，新请求走新宿主 |
| `listingArgs` → JS `providers` / `info` | `off`、`only`、`with`、`ask`、`refresh` 全部保持；asked-only 在启动、hourly、无关插件更新时不调用 vendor，保留每账号上一份列表。仅带 `UserRefresh` 且明确指定 provider 才给 models hook `refresh: true` |
| `makeClient.auth.set` / `inScope` | 按当前账号整体替换认证；hook 执行中已退出的账号不能复活；内容未变不发事件；写失败必须原错误拒绝并记录 `auth.set: saving the sign-in:`。`again` 的区别保持，不能因 body 的新 AsyncLocalStorage 丢失账号作用域 |
| `usage` / `usageOptions` / `usageOf` | `asked: true` 仅用户发起；自动切换仅原有 `printOnly`，没有值时保持 undefined，不隐式续期或启动交互登录 |
| `loadPlugins` 能力与搜索 | `askedOnlySearches: true` 保留；gateway 仅 Settings 明确命名该 provider 时才搜索，不能因 transport wrapper 的旁路误读能力 |
| `hop` / `doFetch` / `fetchAs` | 原供应商请求仍走同一插件、账号、代理、auth loader、headers、signal 和响应头处理；`uploadScope` 与 `scope` / `via` / `listing` 相互独立且并发无串用。选择 carrier 发生在原 Response 产生之后 |
| 原始 body 的准入与回退 | 仅数值 loopback 合成 origin 和一次性 permit；未消费、未 clone/tee/重包、未锁定且原生 reader/iterator 未替换的原 Response 才走 carrier。其他情况必须走原协议，保留 body identity/used/locked 的可观察状态 |
| `call.push` / `body.Read` / `giveUp` | head → 唯一 native-upload → final 的顺序；不能混入 chunk。保留 call/stream 限额、取消、关闭、最终 answer 错误优先级、host retirement、idle deadline 和资源释放。Go `fetchLine` 的原 serializer 需携带新 permit，关闭试验时 wire 仍完全相同 |
| probe / socket / half-close | permit 仅一次且属于该 call；错误方法/路径/token/重复连接拒绝。短写等待 drain；正常 EOF 等 204。source 抛错先写半关闭，接收端排完已写完整片段后 502，最终仍保留源错误；取消立即停止，不等待 30 分钟。ACK 过早、畸形、超过 8 KiB、断连和等待中取消均有界结束 |
| `startOn` / `noteLoaded` | 保留候选跳过 Held 本地插件、追加其错误状态及记下本次列表的逻辑。LastLoaded 的列表指纹用例不是对不可读插件或真实 init 的完整验收 |

这 16 个完整函数在离线回放后文本未改变，只能支持“补丁未直接覆盖新实现”的判断。全局 fetch 包装、异步作用域、共享控制管道和资源生命周期仍会改变运行中的组合，必须运行下面的真实检查。

## 必须阻断的假阳性：隔离 runner 丢失开关

`build/lite/verify.py` 会调用 `sandbox.environment()`，后者只保留少量系统环境变量，**外层 `MAGPIE_LITE_NATIVE_UPLOAD=socket python ...verify.py` 不会把开关或 report 路径传给 Go 测试**。这样所有传输测试可能为绿，却走了原路径。本轮尚未实现新的启用 carrier 的 Go runner，因此该阶段明确阻断，不允许记录真实传输通过。

后续独立 runner 必须在隔离环境生成后显式写入合成 carrier 开关和 report 路径，不扩展凭据环境白名单；记录实际子进程开关、Go/Bun 与最终 overlay 摘要。每次运行必须保存原始 `opened` / `complete` 轨迹，并由 [check-carrier.py](check-carrier.py) 核验，不能只看响应相同或退出码 0。

现有四场景 gateway fixture 的候选计数应为 **4 opened / 2 complete**，原版 control 为 0 / 0；cancel、截断不记 complete。socket 必须显式 `--reference control`，不能仅与同样优化过的 iterator 比较。gate 拒绝缺失/伪报计数、错误参考、额外或乱序事件以及响应差异。

```bash
python -B "$proposal/check-carrier.py" --mode socket \
  --report "$evidence/gateway-parity.json" --out "$evidence/carrier-assertions.json"
```

[validator-fixtures](validator-fixtures/index.json) 保留 iterator/socket 的预期正例，以及**故意关闭 socket、响应仍相同却因 0/0 退出 1** 的负例。它们只是 Python validator 输入，不是传输实测。未来 CI 还必须对同一真实二进制故意关闭 carrier 重跑一次，确认该 gate 拒绝，才能证明开关确实参与验收。

## 最小真实测试组合与顺序

完整精确 selector、28 个 `(package, top-level test)`、源码 blob/SHA 在 [test-plan.json](test-plan.json)。当前固定源码预期 **28 顶层 + 19 子项 = 47 test pass，3 package pass**；这是预期，尚未运行。先在 Ubuntu 做同一最终 overlay 的入口回归，carrier 关闭，避免普通夹具未设置数值 loopback `FAKE_BASE` 而提前失败。

| 组 | 必选真实上游用例 |
| --- | --- |
| asked / 刷新入口 | plugin 的 `TestAskedOnlyListedWhenAsked`、`TestRestartForListsTheChangedPlugin`、`TestUserRefreshTellsTheModelsHook`；provider 的 `TestFetchNewLeavesAskedOnly`、`TestAskedOnlyFetchedWhenAsked`、`TestRefreshListsTellsPluginsToRefresh`、`TestAgyRefreshTellsItIsAsked`；gateway 的 `TestAskedOnlyPluginSearchesOnlyWhenNamed` |
| 认证 / 列表 / 重启 | plugin 的 `TestFailedAuthSetIsLogged`、`TestSaveWhileListedListsOnce`、三项 `TestReload*`、`TestLastLoadedIsTheListsOwn`、`TestRestartFinishesTheReply`；provider 的 `TestSignInSaidOfAnUnlistedProviderIsNotListedAgain`；gateway 的 `TestPluginModelsListedWhileTheHostReloads` |
| 代理 | plugin `TestPluginProxy` 与 gateway `TestPluginModelListThroughAccountProxy`，区分全局、账号、direct 和两账号的列表 |
| 修改处的 Go 协议 | `TestHostStreamRefusesRepeatedHeadAndUnknownEvents`、`TestHostStreamRefusesBadFrames`、`TestHostStreamHeadChunksFinal`、`TestHostStreamCreditIsPerDeliveredByte`、`TestHostFinalBeforeDrainHoldsTheSlot`、`TestHostBodyCancelEndsAStalledRead`、`TestHostBodyCloseDuringRead`、`TestHostStreamKeepsChunkOrderAndAnswer`、`TestFetchBodyWireIsUnchanged` |

严格解析 Go JSON，每个指定顶层和全部子项必须一次 run → pass，3 个 package 必须 start → pass，拒绝 fail/build-fail/skip、缺失、重复、额外顶层或损坏/空 JSON。预期子项为 reload 的 2+2、重复 head 的 2、坏帧的 5、请求 wire 的 8，合计 19。固定 `-count=1 -p=1`；Go1.26.8/Bun1.4.2 版本预检失败不接受为 skip。使用同一候选 `verify.py --overlay` 保持原隔离机制，另用独立严格 event checker，不能只用宽松的 `summarize()`。

然后在启用每种 carrier 的隔离 runner 中运行真实 Bun 的 `TestFlowSlowReaderGetsTheWholeReply`、`TestFlowCancelAfterHeadStopsTheVendor`、`TestFlowEarlyCancellationStressStaysHealthy`。它们设置自己的数值 loopback `FAKE_BASE`，但仍须保存激活轨迹。尤其 cancel-after-head 可能在内部上传建立前就取消，**不能替代“等 opened/首片段后才取消”的 carrier 夹具**。不选择依赖 Node 的 JS 替身或默认 skip 的 `TestFlowBigReplyProd` 来冒充这一层。

最后使用同一候选最终二进制，在 Linux/macOS/Windows 逐一验证：

1. 原 `verify_gateway.py` 的 control/iterator，以及补过 helper 的 control/socket（`--reference control`）。四场景覆盖背压、客户端断连、超过 100 MiB SSE、截断保留完整帧及后续恢复，保存每种模式的 raw trace；再执行上面的故意关闭负控。现有 `.github/workflows/lite-plugin-body-contract.yml` 仅 checkout HEAD，不能直接拿来证明 AAC 候选。
2. 复用 `compare_accounting.run_check` 的两插件 × 正常/晚发错误四场景，比较原 control 与候选 carrier 的字节、路由、用量和错误。原 CLI 的 `--transfer` 会给两侧同一模式，**不能把未补丁 baseline 与候选都设 socket**。独立包装器须明确两侧模式、二进制和 SHA。
3. 新增最少的组合夹具：两账号并发暂停流时执行 asked/models/usage/auth RPC；真实 carrier 传输中重启；auth.set 写失败后的 permit/slot 清理与健康请求恢复；原 Response 的 retain/clone/consumed/repack/custom reader 回退；permit/frame 准入及 socket 的短写/ACK/half-close/cancel 边界。具体断言在 test-plan。它们尚未实现，是接受新 source lock 前的缺口，不能用上述不经过 carrier 的用例抵消。

`measure.py --mode clone|retain|repack` 现有代码依赖性能 sampler，不作为跨平台行为验收命令；应抽出无采样、带超时和清理的夹具。此处不重复 30 并发资源测量，与 Rust 30 工作独立。

## 哪些已有证据不能代替 carrier 验收

- 三项 plugin `TestReload*` 用 `refreshProviders` 替身；gateway 的 reload 模型用例关闭真实后台 listing。它们证明缓存/列表契约，不启动真实 carrier。Go `host_test.go` / wire 用例以 pipe/fake host 测 Go 状态机，也不运行 Bun。
- asked/models/usage 用例多数走普通 RPC，`uploadScope` 只包住 fetch 的插件 f；它们能发现代码回归，不能证明二进制正文路径发生。`TestFailedAuthSetIsLogged` 的写失败发生在 Response 产生前，更不是成功 carrier 的正例。
- 已绿的 11 项和 19 项候选行为 CI 用的是未叠加这三份补丁的候选。它们仍有价值，但没有这次 overlay 的二进制或激活轨迹，不能直接沿用为传输证据。
- 当前准入只允许合成数值 loopback，尚未推广到真实供应商；本方案不会据此声明生产传输、完整插件生态、迁移/同步、GUI 或资源目标全部兼容。

## 本轮实际完成的离线检查

[source-check.json](source-check.json) 记录三份运行时补丁顺序、每阶段全部输出 SHA、原两层 guard 的真实失配、16 个完整函数文本保持，以及单独的 helper patch。原 baseline 两项、旧 carrier 输入/输出的两项、旧 half-close 的 host.js 仍失配，未被改成“通过”。[offline-checks.json](offline-checks.json) 与 [9 项 Python unit 日志](validator-unit-tests.txt) 记录正负 fixture 和 guard 拒绝变更字节；没有 Go/Bun 实测结果。文件摘要在 [files-sha256.json](files-sha256.json)。

审阅顺序建议：先审 proposal 的精确输入和代码契约，再审隔离 runner 的显式环境与故意关闭负控，补齐组合夹具并跑实际矩阵，核验真实产物后再决定是否给新的**实验 source lock** 单独版本。生产兼容锁升级仍需独立的完整验收。
