# Unicode 账号键兼容性验证

Go 1.26.8 的编译结果报告 Unicode 15.0.0，Rust 1.100.1 的编译结果报告 Unicode 18.0.0。两边逐一检查了 1,112,064 个标量，并把每个标量放在混合标签两端核对完整的去空白和小写链。25 个空白码点一致。75 个小写差异全部来自 Rust 新增的映射，校正以 27 个连续区间保留 Go 的结果，修正后全量一致。[全量差分](scalars.json) · [校正与生成方法](../../../../build/lite/experiments/account-key-unicode/README.md)

旧候选把 `U+1C89` 转成 `U+1C8A`。无旧记录时，它算出的公开回退 ID 是 `78bb450e81b9188b`，Go 是 `5f3e546c3d65af22`。存在小写字母对应的旧记录时，旧候选还会选中该记录的 ID。使用 b6 原版 `LoginID` 与候选 `public_id` 的八个合成查找用例复现了这两项差异，校正后全部匹配。场景也覆盖合法旧行、首条空 ID、命名空间以及内外空白。[账号 ID 差分](lookup.json)

新候选以原测量的 Rust 优化和裁剪参数构建，二进制 SHA-256 为 `b77e99093aac7ffae62e79ea55945406c0f5c353a2f29ba54e219e7b341a22c5`，原五个单元测试全部通过。构建报告里的临时绝对路径记录了实测位置。源码清单核对了原 `pins.rs` 与独立候选的生成文件。新的候选需要独立资源测量，历史 30 并发数据归属于其原二进制。[构建记录](build.json) · [单元测试日志](unit-tests.log) · [候选源码摘要](account-key-unicode-sources.json)

## 已安装插件功能对照

在 Linux 上用新二进制和同一 Bun 1.4.2 运行原版 B6 FakeCo 已安装插件夹具。三种路径都与仓库冻结的 Go 记录完全匹配，并在规范化之前核对了原版公开账号 ID 和 pin。三次启动都使用 Go 保存的原始账号文件，运行中原子替换为 Go 保存的关闭账号状态后，同一 Rust 进程读取了新状态，且显式 pin 仍能调用该账号。两个套接字路径分别完成五次请求体上传。[原分帧](contract-framed-v2/result.json) · [套接字](contract-socket/result.json) · [套接字和目录索引](contract-indexed-isolated/result.json)

冻结的 `go-result.json` SHA-256 为 `8bd5a5c365e78bfb6b21db79a2f40936c6fb3dc7ea28b02be7c5cd674d64d666`，原版源码为 `b6c843dbad7029f16d0d74a994b7c490b2299e10`。首次误用旧临时对照时，夹具在发出厂商请求前拒绝了缺少 Go 原始账号快照的输入。[冻结的 Go 记录](../../../benchmarks/2026-12-03-linux/rust-installed-provider/go-result.json) · [启动账号文件](../../../benchmarks/2026-12-03-linux/rust-installed-provider/logins.boot.json) · [关闭账号文件](../../../benchmarks/2026-12-03-linux/rust-installed-provider/logins.off.json)

索引对照使用新生成的隔离适配器。Bun 进程 `356695` 留下一条回执，验证同一份目录哈希并加载了 326 条索引记录。适配器配置中的 Bun 绝对路径记录了实测位置。这批结果覆盖单一合成插件夹具和本机环回服务。新二进制的资源占用仍待实测。[索引回执](index-adapters/indexed/indexed.jsonl) · [适配器配置](index-adapters/indexed/config.json) · [适配器来源](index-adapters/source-hashes.json) · [存档校验](SHA256SUMS)
