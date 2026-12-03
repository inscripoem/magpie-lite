# 可选 Linux CLI 下载包

默认构建仍生成完整原生程序。`lite-cli-tar` 是额外的手动下载格式入口，只打包已经存在的 Linux CLI，不重建或替换 raw 文件，不接入自动更新。

```sh
make -f Makefile.lite GO=/absolute/go lite-cli
make -f Makefile.lite GO=/absolute/go lite-cli-tar
```

默认输入是 `dist/magpie-lite-cli`，输出是 `dist/magpie-lite-cli-linux-<arch>.tar.gz`。可显式指定已有版本和新输出：

```sh
make -f Makefile.lite GO=/absolute/go lite-cli-tar \
  LITE_PACKAGE_INPUT=/absolute/magpie-lite-cli \
  LITE_PACKAGE_ARCH=amd64 \
  LITE_PACKAGE_OUTPUT=/absolute/new-download.tar.gz
```

需要 Python 3 和构建时使用的 Go，建议在 Linux 的 POSIX 文件系统生成。工具只读取 Go build info，确认 command/module 都是 `github.com/yetone/magpie`、平台为 Linux、包含 `nogui` 且架构匹配。它不执行输入程序。

归档中只有 `magpie-lite-cli` 一个普通文件，保留输入的 Unix 执行权限。owner/group、时间固定为 0，用户名/组名及 gzip 文件名为空，gzip 使用通用级别 6。固定输入字节、权限及 Python/zlib 工具链时，输出不受输入路径或文件时间影响。整个过程流式处理，生成后流式校验内容 SHA-256、成员数量、模式及固定元数据，再原子发布新文件。

已有输出（包括悬空符号链接）会报错并保留原内容；不会自动覆盖。输入必须是普通可执行文件，不接受符号链接、特殊权限、错误 command/module、平台或架构。输入在打包过程中改变时不发布结果，临时文件会清理。

```sh
tar -tzf dist/magpie-lite-cli-linux-amd64.tar.gz
tar -xzf dist/magpie-lite-cli-linux-amd64.tar.gz
./magpie-lite-cli --version
```

这只减少下载字节，解包后的安装大小和程序运行内存不变。现有 raw 自动更新产物、签名与更新格式继续使用原流程。此入口不发布文件，也不代表已建立 Lite 的独立发行渠道。

本次实测的 6edf1889 开发 CLI 原始大小为 94,015,650 B，单文件 tar.gz 为 39,601,395 B；解包 SHA-256 与原文件相同。七项打包测试及真实 Make 入口、GNU tar 读取和已有输出保护均通过。[来源、原始压缩数据及验证记录](experiments/release-package-audit/README.md)
