# 下一批离线上游行为 CI 方案

仅审阅固定上游 `aacffe670990772e0373f37ab3cb0e19df685fc8` 的实际测试与 helper。建议继续使用 Lite `f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0`、候选树 `dcf7117cb0030184fff35c359f2bb70d77789f74`。这是待执行方案，没有本地运行 Go、Bun、测试或大进程，没有修改现有脚本或生产代码。

推荐首批 **Ubuntu、Go 1.26.8、Bun 1.4.2，19 个顶层测试、4 个 package**。完整名单及核查条件在 [文本 manifest](behavior-next-plan.json)。当前源码有 9 个子项，预计共 28 个 pass 事件；这是源码推导的预期，不是运行结果。不要直接把该名单矩阵化到 Windows：`claudeMadeFirst` 在 Windows 明确 skip，因为它使用 shell 脚本代替 Claude Code。

## 具体用例与离线依据

所有测试名均来自上述固定上游，以下源码路径相对仓库根目录。

| 包 / 测试 | 实际覆盖 | 依赖及边界 |
| --- | --- | --- |
| plugin `TestLastLoadedIsTheListsOwn` | 未记录、有效记录、plugins.json 改变后失效、明确记录空列表 | `lastloaded_test.go`，只读写临时 HOME 的 JSON，不需要 Bun。没有损坏/不可读缓存的断言 |
| cli `TestOneShotCommandsStartNoPluginHost` | 多个只读命令含 plugin list/json 不另启 host；作为服务读取时仍可启动 | `plugin_host_exit_cli_test.go`；Bun + 本地 FakeCo，初始化后关闭 host 再检查，命令错误不会被当作该用例的功能成功，只断言宿主启动行为 |
| cli `TestPluginListAsksNoSignIn` | 文本/JSON 列表保留账号，不调用 models hook、不更新或标记登录失效 | 同一文件；Bun + FakeCo，使用临时 models.log、logins.json 和伪 OAuth |
| cli `TestPluginLoginToAnAccount` | --account 大小写/两种参数形式、误登另一个账号、未知账号、--no-open | `plugin_login_cli_test.go`；Bun + FakeCo。opener 被替换成计数器，不打开浏览器；没有账号专属代理断言 |
| cli `TestPluginLoginTakesTheLapseOff` | 重登清除既有 lapse 标记 | 同一文件；Bun + FakeCo，opener 为 no-op |
| cli `TestPluginLoginReadsUsageAfresh` | 重登后丢弃旧 usage 401 缓存并读取新结果 | 同一文件；Bun + FakeCo + httptest.NewServer，可控 401/200，无真实供应商 |
| provider `TestCodexSignKeepsTheClientsName` | Codex Desktop/exec 标头保留、未知客户端回退、Settings 显式客户端覆盖 | `codex_request_test.go`；`signIn` 写临时伪 JWT 与 models_cache；`isolate` 替换 Keychain 并禁用真实 CLI 下载；只构造/签请求 |
| provider `TestClaudeSignInRequiredDoesNotBlameTemporaryFailures` | 已撤销、过期、401 与临时网络/刷新失败的词句分类 | `claude_auth_test.go`；纯表驱动，不需真实登录 |
| provider `TestClaudeCodeSignInLostByKind` | error kind/status/词句组合，403 与临时失败边界、提示位置 | 同一文件；纯表驱动，无供应商访问 |
| gateway `TestCodexAppTurnSaysTheAppOnEveryAccount` | 两个伪账号、529 后切换账号，每次仍保留 Desktop 标头；其他 agent 保持 CLI 身份 | `codex_desktop_client_test.go`；临时 auth.json/logins.json + 本地 httptest，CodexBase 指向 loopback |
| gateway `TestClaudeAuthFailureFallsBackWithoutRetryingTheLogin` | 失效账号仅调用一次，后续走健康账号；failAuth 不按普通暂时失败休息 | `claude_auth_test.go`；本地伪 Claude shell 程序及伪 token，清理 subscription 子进程 |
| gateway `TestClaudeAllRefusedSaysSignInAgain` | 所有账号失效时提示重新登录 | 同一 helper；不运行真实 Claude Code |
| gateway `TestClaudeCodeNotLoggedInIsNotAskedAgain` | 三种失效词句，第一次只调用一次、第二次不再运行账号 | 同一 helper；3 个实际 t.Run 子项，Ubuntu 可运行，Windows helper 明确 skip |
| gateway `TestClaudeCodeTemporaryAuthErrorIsAskedAgain` | 同为 authentication_failed 的临时失败仍可重试、不归入失效登录 | 同一 helper；本地伪 Claude 程序，观察实际调用计数 |
| gateway `TestSignInWordsFromAnotherVendorRest` | 另一个供应商说相同认证词句时走普通休息/回退，不被当成 Claude 登录失效 | 同一文件；两个本地 HTTP 供应商，2 个实际 t.Run 子项 |
| provider `TestAgyRefreshTellsItIsAsked` | 手工刷新/CLI RefreshReport 带 asked，自动切换只带 printOnly，按正确账号派发 | `agy_asked_test.go`；Bun + 仓库 FakeCo 改作 agy-cli + 本地 httptest 记录 query。没有安装 agy 或真实续期 |
| gateway `TestPluginToldUsageBooksEachCallOnce` | Messages whole/streamed、Chat translated whole/streamed；客户端看到上下文窗口，账本扣除 estimated、加入 deferred，Chat 转换后不泄露 magpie_* 字段 | `plugin_told_usage_test.go`；4 个 t.Run 子项，使用内存 fake 与本地 HTTP，不启动 Bun，也不安装 agy-cli |
| gateway `TestPluginToldUsageWithoutMarksBooksAsTold` | 老插件不带私有标记时继续按原值记账 | 同一文件；纯 Usage 结构转换 |
| gateway `TestEstimatedCacheComesOff` | cache/read/write estimated 扣除不低于零，Anthropic Usage 重建结果去掉私有标记 | 同一文件；纯 Usage 结构转换 |

`cli/main_test.go`、`provider/kiro_main_test.go` 与 gateway 的 `main_test.go` 都保留上游临时 HOME / Offline 机制。provider 的 `isolate` 禁用真实 Claude 下载、替换 Codex Keychain；gateway 在 PATH 放入 stand-in 后运行伪 CLI。CLI 的 registry 查询读取本地 registry 配置，不查询远端仓库。依赖准备阶段的锁定 Go modules/SDK 下载与选定测试的离线执行应分开记录。

## 严格核查方式

1. CI 校验三个固定 SHA 和实际 merge-tree，再创建隔离 source。工作流/helper 的提交与被测 Lite base 分别记录。冻结 manifest、测试文件/helper 摘要、Go/Bun 实际版本和完整命令。
2. 沿用 `build/lite/verify.py` 的临时 HOME、固定缓存、`nogui` 和显式 `--bun`；建议先用 `--parallel 1`，`-count=1`。测试使用共享 package 状态与清理钩子，不需要同时启动多份 suite。
3. 预检实际 Bun 必须为 1.4.2。`testenv.Bun` 对缺失/过旧 Bun 会直接 skip；不能依靠 go test 的退出码判断这些测试确实执行。
4. 对 **(完整 Package, 顶层 Test)** 建立 19 项 required 集合，逐项要求一次 `run` 和一次 `pass`；四个 package 都必须 `pass`，进程退出码必须为零。缺失、重复顶层结果、空/损坏 JSON、package fail/skip、build-fail 都失败。
5. 每个所选顶层的全部子项都禁止 fail/skip。以第一个 `/` 分离顶层，不能假定子项只有一层：Claude 的词句含 `/login`。另核对三个具有 t.Run 的用例分别出现 3、2、4 个子项 pass。区分 19 顶层与预期 28 个 pass 事件；数量不符先查原始日志，不改预期放行。
6. 保存原始 Go JSON、stderr、source/tree、versions、assertions 与 artifact 的大小/SHA-256/CRC。`TestMain` 可能在测试后发现 guard/清理错误，顶层已 pass 也不能覆盖 package/进程失败。完成后才能记录通过。

## 可选的小型补充

不计入主批 19 项：proc 的 `TestBrowserIsTheOneBrowserNames`、`TestOpenBrowserGoesByBROWSER`、`TestOpenBrowserRefusesASwitch` 可补足 BROWSER 解析与 switch 拒绝。后两项替换 startBrowser，实际不会启动浏览器。CLI 的 `TestStaysOffTheNetwork` 可验证 Offline 拒绝外部请求的 guard。加入时应更新 required 集合和 package/event 预期，不能混入后仍写 19 项。

本批排除 `TestExitEndsPluginHosts`（Windows 的 signal 子项明确 skip）、`TestClaudeClearedKeychainDoesNotFallBackToStaleFile`（平台相关 shell/keychain fixture）和 CLI 安装器测试。初批不需要真实 Claude/Codex/agy CLI、私有账号、系统 Keychain 或浏览器会话。

## 覆盖边界

这批能验证固定版本的登录管理状态、标头/失效分类、asked hook 和 told/estimated/deferred 记账行为。它不验证真实供应商 OAuth/设备登录、实际令牌续期、账号专属代理、系统 Keychain、Windows/macOS 登录流程、损坏 LastLoaded 缓存、跨机用量结算/归档导出、完整插件生态或自定义低开支传输的故障/取消。实际 GUI、30 并发资源和兼容锁升级仍需独立验收。
