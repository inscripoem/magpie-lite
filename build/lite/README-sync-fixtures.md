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
