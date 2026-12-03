# 模型目录索引的准备与存储成本

本实验核算[按提供商读取目录](../rust-installed-provider-index/README.md)在负载测量外产生的索引成本。它复用 SHA-256 锁定的 [Go 索引写入器](../go-bun-catalog-index/writer/index.go)，在独立新进程中比较完整解压后生成索引、预生成元数据后流式初建、更新目录与相同目录复用。生产 `Seed`、`Sync`、默认运行时和同步文件均未修改。[实测与限制](../../../../docs/benchmarks/2026-12-03-linux/catalog-index-costs/README.md)

## 复现

需要 Linux amd64 与 Go 1.26.8，无网络请求。`--out` 必须指向尚不存在的目录。脚本先验证[输入摘要](source-lock.json)，在临时模块中复制原索引写入器并编译探针。编译、生成、各轮测量依次完成，没有并发负载。生产目录、真实账号和模型凭据均不参与。

```sh
repo="$PWD"
work=$(mktemp -d)
python3 -B "$repo/build/lite/experiments/catalog-index-costs/run.py" \
  --repo "$repo" --go /workspace/.tools/go/bin/go \
  --out "$work/report" --trials 5
```

输出包含逐轮 `result.json`、预生成索引前缀、原独立 manifest，以及只用于字节核算的独立提供商 gzip 成员。临时模块、探针二进制和每轮目录在成功结束后删除。`driver.go.txt` 在隔离模块中成为 `main.go`，不会加入仓库的默认 Go 构建。

## 测量边界

固定源文件可以留在操作系统 page cache 中。本实验测量新进程启动及从 gzip 重新生成目录，没有清空系统缓存，也不代表冷盘启动。所有探针使用 `GOMAXPROCS=4`，没有注入 GC、内存上限或特殊 GC 参数。

| 路径 | 操作窗口中的工作 |
| --- | --- |
| `make-prefix` | gzip 完整解压、原始缓存发布、原写入器的扫描、manifest 构造与索引发布，提取前缀落盘。只运行一次，用于构建阶段核算。 |
| `seed-full` | gzip 完整解压到内存、原始缓存原子发布、原写入器生成并发布索引。 |
| `seed-prebuilt` | 解压并检查预生成前缀，以 64 KiB 缓冲将同一解压流写入原始缓存与独立快照，同时检查原文 SHA-256，依次发布原始缓存和索引。 |
| `update-index` | 已收到的有效目录字节发生变化，沿用原 `keepFetched` 的旧文件读取与比较方式，原子发布原始缓存后调用原写入器。 |
| `same-index` | 已收到的目录字节相同，读取并比较旧文件、更新时间，原写入器校验并保留已有索引。 |

操作耗时、进程 CPU 和 `runtime.MemStats` 的 `TotalAlloc`、`Mallocs` 增量使用同一窗口。输入 gzip、预生成前缀和更新响应的文件读取位于窗口之前，结果回读校验位于窗口之后。更新路径没有测量 HTTP 下载、`Sync` 的 typed JSON 校验、labs/embedding 刷新或其他网关操作。更新输入仅在原始目录末尾增加一个 JSON 空白字节，保持提供商字段相同。

峰值 RSS 使用原生子进程的 `/proc/self/status` `VmHWM`，Linux 的 `kB` 乘 1,024 转换为字节。读取发生在操作结束后、结果验证前，窗口覆盖新可执行进程启动、输入读取和操作。计数器缺失、单位不符或数值为零会使检查失败。探针内没有子进程；外层另记整个 Go 子进程的墙钟耗时，包含启动、输入读取、验证与 JSON 输出。Python 的生成/压缩/编排和 Go 编译没有计时。`make-prefix` 也没有计入随后 Python 对前缀的 gzip 压缩，所以其数值只表示表中已测阶段。

初次诊断发现 `getrusage(RUSAGE_SELF).ru_maxrss` 会保留 Python 父进程 fork/exec 前的高水位，所有候选都显示约 100 MiB。保留该[诊断记录](../../../../docs/benchmarks/2026-12-03-linux/catalog-index-costs/rusage-diagnostic.json)解释计数器选择。最终结果中的 `rusage_maxrss_bytes` 仅供诊断，候选峰值取 `process_peak_rss_before_verification_bytes`。

## 保存的字节与语义

每次操作结束后分别回读原始缓存和索引负载，检查完整字节及 SHA-256 一致。生成时逐个回读全部 326 个提供商的原始切片，并比较其每个 JSON 字段。更新前打开的旧索引描述符在替换后仍须返回原来的完整目录。相同输入不得发布新索引。损坏的预生成 gzip 前缀必须拒绝，不能发布原始缓存或索引。

本次原生探针采用 [Go/Bun 集成实验](../go-bun-catalog-index/README.md)的 `MPCAT1` 单文件格式。此前 B6 配对负载使用独立 manifest 与原始快照。本次没有把集成格式读取器接入 B6 宿主，因此不能直接把两次结果拼成同一已验证运行时。

原始 `models.json` 继续使用上游 JSON 字节与时间语义。索引是可删除、可重建的派生文件，元数据绑定原文摘要。独立不可变负载用于保留已经打开的旧目录代际。直接索引可被原地覆盖的原始缓存，会破坏旧描述符保留原文的保证。

独立压缩提供商的输出只检查生成数据的无损性。其运行时读取器没有实现，不能据此认定插件、刷新或 last-good 行为已经兼容。

## 正式整合需要的工作

构建时从同一份 bundled gzip 生成压缩前缀，并用原文和 manifest 摘要守卫，目录更新时同步重建。运行时可把流式初建放入现有原生运行时，复用现有原始缓存的原子写入、mtime、锁和失效通知。该实验不需要新增常驻进程；探针本身不应进入发行包。

`Sync` 验证并成功发布原始缓存后再尝试派生索引，索引失败保留原始成功结果及原读法。缺失、损坏、不匹配或过旧的派生文件须回退。选择单文件格式还需采用对应的 Bun 读取器并接入 B6。正式集成仍需在真实 `Seed`/`Sync` 调用链验证锁竞争、磁盘和权限失败、只读目录、旧快照代际、同时间戳变化，以及 Linux、macOS、Windows 的替换语义。这些检查还需包含现有 Bun 生命周期和插件差分，当前微实验没有替代它们。
