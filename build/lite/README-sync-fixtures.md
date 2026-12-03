# S3 与 GitHub 同步互通检查

用固定基线的 Magpie 和同平台的 Lite 可执行文件运行。每种后端都轮换首次写入者，然后让两个程序通过真实 CLI 互相发布和接收变更。

```sh
python3 build/lite/remote_sync_roundtrip.py /path/to/upstream /path/to/lite --backend s3
python3 build/lite/remote_sync_roundtrip.py /path/to/upstream /path/to/lite --backend github
```

夹具绑定环回地址并为两个程序分别创建临时配置。检查包括 Unicode 供应商名称、语言、模型、请求头、多个 API key、插件选项、合成 OAuth 凭据和机器本地的 Lightweight 偏好。另用错误口令尝试加入同步，确认客户端拒绝解密且服务器备份没有被覆写。

S3 夹具重算 SigV4 签名，并要求首次写入与两次更新带有正确的 ETag 条件。GitHub 夹具使用临时裸 Git 仓库，要求首次创建及后续非强制 ref 更新都进入提交历史。GitHub 检查需要 Linux、Git 和 OpenSSL。生产二进制使用固定的 API 地址，夹具在本地终止该地址的 TLS 连接并直接生成响应。临时证书只供测试子进程使用。

两项检查覆盖小型合成配置的实际二进制读写及基础传输行为。大文件切片可用上游夹具用例复查。云端权限与服务策略需要各自的实际环境验收。

已完成的 Linux 运行、二进制 SHA-256 和原始输出见[同步互通记录](../../docs/checks/2026-12-03/s3-github-roundtrip.json)。

## 上游 Library 版本迁移检查

手动运行 **Lite upstream Library migration** 工作流。它构建旧版 Magpie、精确候选 Magpie，以及候选提交与指定 Lite 基线的试合并产物。输入保留完整提交和预期试合并树的 SHA，构建和结果写入运行器临时目录。两侧使用相同的 Go 和 headless 构建配置，报告保留每个产物的 Go 构建信息和 SHA-256。[工作流](../../.github/workflows/lite-library-migration.yml)

已有这三个二进制时，Linux 上可以直接检查。省略 `--backend` 时只测备份文件。WebDAV 需要 rclone，GitHub 需要 Git 和 OpenSSL。

```sh
python3 -O build/lite/library_version_roundtrip.py /path/to/legacy /path/to/upstream /path/to/lite \
  --backend webdav --backend s3 --backend github
```

口径以外层加密封套的 `version` 为准。默认完整库、明确跳过整个库、明确传入空的技能和 MCP 列表都用 v1。只省略技能、只省略 MCP 或同时省略两项的备份用 v2。两侧互换写入者，核对技能文件及分组、MCP 命令参数环境及图标、共享说明和合成设置凭据。旧版拒绝真正由候选写入的 v2，源文件和本地用户数据应保持原样。候选用完整 v1 回导恢复后汇合的可迁移数据，覆盖旧版回退路径。

同步检查覆盖已有 v1 服务器保留停同步的部分、重新开启后的合并，以及部分首写产生的 v2。旧版必须保留 v2 远端原件，完整同步的候选客户端加入并补齐缺失内容后，旧版可以读取恢复为 v1 的文件。S3 与 GitHub 本地夹具验证主备份文件。定时备份、跨电脑代理记录和各平台的路径适配由候选的独立测试覆盖。

直接让旧版改写新版正在使用的目录有额外的兼容边界。用合成配置和精确旧版 CLI 测得，旧版写 `sync.json` 时会去掉 `skills` 和 `mcp`，写 `library.json` 时会去掉新版技能的共享目录来源。需要回退到只读 v1 的旧版时，先在新版本中生成完整 v1 备份，再将可迁移数据导入旧版的独立配置目录。原配置目录继续保留设备独有的设置。

候选 `18ce2cf1` 和对应 Lite 试合并的 Linux 实际运行已通过全部 10 条二进制检查。专项 Go 检查通过 14 个用例及其 4 个子用例，零跳过。候选版本的三平台产物、供应商和插件兼容仍需对应验收。[Linux 结果和原始产物校验值](../../docs/checks/2026-12-03/library-migration-47018137404.json)
