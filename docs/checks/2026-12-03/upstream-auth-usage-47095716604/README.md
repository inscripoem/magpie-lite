# 固定上游候选的离线登录与用量行为核验

[实际运行 47095716604](https://github.com/inscripoem/magpie-lite/actions/runs/47095716604)，attempt 1，已于 2026-12-03 完成。独立复核下载的原始产物后确认：**19 个指定顶层测试、9 个精确子项、4 个包全部通过，0 fail、0 skip**。这是一批选定上游用例的结果，不是完整兼容性或资源占用验收。

## 固定源码与实际版本

| 项目 | 实际值 |
| --- | --- |
| 工作流及 checker 提交 | `c75cc0f5183a4d83abdd41b62fda013c8e878766` |
| 被测 Lite base | `f4fe9511b3a4408d0632f73e6ab58edcfc9ea9a0` |
| 被测上游 | `aacffe670990772e0373f37ab3cb0e19df685fc8` |
| 被测候选树 | `dcf7117cb0030184fff35c359f2bb70d77789f74` |
| CI 临时合并提交 | `5bee9b7e13f90dbdf9d9cbf466726687656be257` |
| 实际 Go / Bun | `go1.26.8 linux/amd64` / `1.4.2` |
| 实际 runner image | `ubuntu-26.04`，`20261122.9.1` |

CI 在隔离 worktree 前重新计算 merge-tree 并严格要求上述树；工作流提交与被测源码分别记录。复核直接读取本地不可变 Git 对象：产物记录的 **22 个测试、辅助及版本文件的 blob 和 SHA-256** 均匹配候选树，且候选 blob 与固定上游相同。两个 checker 的 SHA 对应工作流提交，`verify.py` 的 SHA 对应候选树。没有在本机重新运行 merge-tree 或获取 CI 临时提交对象；树生成的执行证据来自成功的 source 步骤及原始日志。

## 原始事件核查

独立解析 [Go JSON](artifact/go/tests.jsonl) 的全部 187 行，得到 28 次 test run、28 次 test pass、4 次 package start、4 次 package pass，另有 123 次 output。逐项要求名称与固定清单一致，每个 run 在对应 pass 前，子项完整嵌套于父项内，全部测试事件位于对应包 start/pass 内；没有 fail、skip、缺失、重复或额外测试。

| 包 | 顶层通过 | 子项通过 | 覆盖重点 |
| --- | ---: | ---: | --- |
| plugin | 1 | 0 | LastLoaded 与当前插件列表关联 |
| cli | 5 | 0 | 一次性命令宿主、列表不触发登录、指定账号登录、清除 lapse、刷新 usage 缓存 |
| provider | 4 | 0 | Codex 客户端标头、Claude 登录失效分类、Agy 显式刷新 asked |
| gateway | 9 | 9 | Codex 换账号保持身份、Claude 认证回退及重试分类、其他供应商同词句、told/estimated/deferred 记账 |

9 个子项分别属于 `TestClaudeCodeNotLoggedInIsNotAskedAgain`（3）、`TestSignInWordsFromAnotherVendorRest`（2）、`TestPluginToldUsageBooksEachCallOnce`（4），具体名称与每项状态保存在 [核验记录](verification.json)。[实际命令及退出码](artifact/go/result.json) 为 `nogui`、`-p 1`、`-count 1`、显式 19 项 selector，进程退出码 0，Bun 已启用，stderr 为空。实际测试步骤使用 `GOTOOLCHAIN=local`、`GOPROXY=off`、`GOSUMDB=off`；锁定依赖下载在测试前单独执行。CI checker 自身 14 项 Python unit tests 通过。

## 产物完整性与复核

实际 artifact 为 `15712724837` / `lite-upstream-auth-usage`，ZIP **9,604 bytes**，SHA-256：

```text
3f08bda52c903d1cb51684492574a8a7704f4c3cf551a09f538e729a5b3e6627
```

下载字节大小、GitHub API digest、上传日志 digest 一致，10 个成员 CRC 全部通过，解包后的每个文件与 ZIP 字节一致。保留 [原 ZIP](artifact.zip)、[原始 job 日志](job-144216022773.log)、[GitHub 元数据](github-metadata.json)、[逐成员摘要及逐项结果](verification.json) 和 [证据目录文件摘要](files-sha256.json)。

只使用 Python 和只读 Git 对象即可复核，不启动 Go/Bun，不重派 CI：

```bash
python docs/checks/2026-12-03/upstream-auth-usage-47095716604/verify-artifact.py \
  --repo . --output /tmp/magpie-auth-usage-independent.json
```

## 覆盖边界

用例使用仓库 FakeCo、本地 shell stand-in、伪凭据与 loopback HTTP，不依赖私有模型凭据。没有验证真实 OAuth、设备登录、供应商令牌续期、系统 Keychain、账号专属代理或 Windows/macOS 登录路径。LastLoaded 没有损坏/不可读缓存断言；CLI 安装器、额外浏览器及进程生命周期用例未纳入这 19 项。

本批没有覆盖候选 GUI、完整插件生态、完整备份/同步、定制传输的故障取消或 30 并发资源目标。没有修改生产源码、默认 runtime 或兼容锁，也没有把干净合并或源码相同当作功能兼容。
