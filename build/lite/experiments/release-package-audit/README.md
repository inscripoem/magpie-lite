# 发行包与可选 Linux CLI 下载包审计

本次安全可用的减量入口是额外的 Linux CLI `tar.gz` 下载格式。它不改变 raw 文件、默认构建或自动更新，解包后的安装大小和运行内存不变。Wails 反射裁剪仍是假设，不进入生产；SQLite 替换也不建议直接实施。

## 精确输入与实际 tar.gz

输入来自 `6edf1889b1ebb406d0e306c1003fb4637ece7e0a` 的 Linux amd64 开发 CLI，94,015,650 B，SHA-256 `b5a3dc9256309e5cc79c86ea020b408cf53746452630959463413f5c4d8df1f3`。其 command/module 都是 `github.com/yetone/magpie`，tags 为 `nogui,packedassets,grpcnotrace`。原始构建记录见 [input-build.json](input-build.json)。

通过实际 `make -f Makefile.lite lite-cli-tar` 生成的单文件包为 **39,601,395 B**，SHA-256 `73f6b78a65bc9319a025e5d259e4b42bfafd63f5fd4bd8de5a5a69e97446c5df`。成员名 `magpie-lite-cli`，保留原来的 `0700`，uid/gid/mtime 固定为 0；流式解包的字节数与 SHA 和原文件一致。GNU tar 也成功读取。再次使用同一输出路径时返回非零，原包 SHA 不变。[实际验证](tar-validation.json) · [已有输出及 GNU tar 检查](tar-additional-checks.json) · [使用方式](../../README-cli-download.md)

七项测试通过，覆盖元数据确定性、原字节及模式、已有文件/悬空链接、发布时竞争、输入改变、错误平台/架构/command/module、无执行权限及特殊权限，以及 8 MiB 输入的流式内存上限。没有执行输入程序或发起模型请求。

## 原始压缩对照

每种配置执行一次，记录实际子进程 CPU；此表不用于推断应用运行性能。gzip `-n` 固定 mtime 且不写源文件名。zstd `-T1` 是一个压缩 worker，仍可有 I/O 线程，不称作严格单线程。

| 编码 | 下载字节 | 较 raw 减少 | 压缩 CPU | 流式解压 SHA |
| --- | ---: | ---: | ---: | --- |
| gzip -n -1 | 43,315,794 | 53.93% | 1.60 s | 与原文件相同 |
| gzip -n -6 | 39,683,708 | 57.79% | 5.29 s | 与原文件相同 |
| gzip -n -9 | 39,443,821 | 58.05% | 13.90 s | 与原文件相同 |
| zstd -T1 -3 | 38,927,395 | 58.59% | 0.89 s | 与原文件相同 |
| zstd -T1 -9 | 35,801,845 | 61.92% | 2.79 s | 与原文件相同 |

原始参数、工具版本/摘要、压缩与解压 CPU/峰值 RSS、每个压缩文件 SHA 及空间记录均保留在 [result.json](compression/result.json)。实际 tar.gz 使用 Python/zlib 与 USTAR 封装，字节数不会与 GNU gzip 的裸文件实验完全相同。其固定元数据与跨路径/mtime 的确定性由测试验证。

五个压缩实验临时文件验证后删除，释放逻辑字节 197,172,563 B，记录中的可用空间从 690,425,856 B 回升到 887,607,296 B。原始 CLI 未改。[清理记录](compression/cleanup.json)保留每个已删除文件的 SHA。实际待审 tar.gz 仍在独立 scratch，不放入仓库，也未发布。

## 三平台发行口径

`Makefile.lite` 将原生构建委托给上游 app/release-linux/release-windows，保留 packedassets、grpcnotrace、macOS footprint overlay、Windows ConPTY 和 console launcher。默认仍是完整原生程序。当前 Lite 没有独立签名发布工作流；兼容 CI 构建成功与测试 artifact ZIP 的大小不能当作正式下载包大小。

上游真正发布在 `yetone/magpie-releases`，其工作流 blob 为 `e38e1174efc59e3eba93389700a4bf3a3d84e8d8`。macOS 分别构建 arm64/amd64，不是把两种架构放入一个 universal 文件；`.app` 经签名/可选公证后，用 UDZO DMG 和 `ditto -c -k --keepParent` ZIP 发布。Linux/Windows 原生下载是 raw ELF/EXE，Actions 上传时的 ZIP 是 CI 传输封装。[工作流](https://github.com/yetone/magpie-releases/blob/main/.github/workflows/release.yml)

已读取的上游 `v0.1.5504` 只用于确认发布格式，不能与这个开发 Lite 做同版差分。Linux amd64 原生下载为 raw 108,541,240 B，Windows amd64为 raw 113,890,816 B；macOS arm64 ZIP 为 44,580,394 B、DMG 为 49,818,570 B，未下载解开测 `.app` 大小。[原始元数据](upstream-release-v0.1.5504.json)

Bun 没有嵌入应用，`internal/plugin/bun.go` 首次需要时另下载并检查官方 ZIP 摘要，支持显式 `MAGPIE_BUN`。Linux/Windows x64默认选 baseline 构建。实验中的本机 79,500,640 B 来自 `@oven/bun-linux-x64` 覆盖，不能冒充三平台默认下载大小。已有 `pruneBuns` 保留当前和回退版本，不能把重复清理当新收益，也不能用 Boa 组件数字假定可以替换完整 Bun。

## 静态 ELF 与后续候选

真实 6edf CLI 内嵌 ZIP 是 `741af8f9…`，3,546,863 B、409项，解包 10,750,761 B；没有 WebM/JPEG/字体。JS 压缩后 2,732,480 B、CSS 204,560 B、SVG 224,511 B、PNG 314,449 B。页面图片已经不是主要包体来源。[实际嵌入清单](embedded-assets.json)

CLI 的 `.text` 约44.31 MB、`.gopclntab` 约28.80 MB。静态函数 PC 区间中 SQLite/libc 约2.26 MB，不能把所有 metadata 归给 SQLite或声称全部可删。现存原生 Linux 文件来自更旧的407项资源版本，不能与409项 CLI 直接做收益配对。[ELF原始归属](elf-attribution.json) · [静态读取脚本](elf_audit.py)

Wails候选只值得做独立受控探针。目前生产 `application.New` 没有 Services，内部生产源未找到 NewService/RegisterService；Wails beta.24 的 App.Run→startupService→Bindings.Add→getMethods 仍链接反射方法枚举，旧原生 ELF 中也确实存在 getMethods。最小试验可仅覆盖依赖中的 getMethods 枚举路径，但必须先守卫 SDK源码和全部编译依赖，证明没有静态或动态服务注册，并以新增服务会拒绝构建的负向用例、三平台窗口/事件/HTTP/插件行为验证。注册可达性不明时继续保留原版，不能默认裁剪。目前没有构建收益数据。

SQLite 所有生产入口集中 `internal/sqlitedb`，但换 C 驱动需要对齐固定版本、完整编译选项、查询/错误/事务/WAL/文件锁及异常环境兼容，而且改变当前 CGO=0 CLI 的工具链。当前静态证据不足以支持这个高风险方向。

此目录不包含 CLI、tar.gz、gzip 或 zstd 二进制产物。来源与验证数据可按 [source-lock.json](source-lock.json) 和 `SHA256SUMS` 核对。
