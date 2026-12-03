# Go 和 Bun 模型目录索引试验

试验只在 `MAGPIE_LITE_CATALOG_INDEXED=1` 时启用。Go 在原目录写入成功后发布独立的派生缓存。缓存以一次重命名发布，包含有校验和的偏移索引和一份原始 JSON 字节。Go 保存、同步和读取模型目录的原有路径仍以 `models.json` 为准。

Bun 按原规则决定何时重载。在读取新代次时，它用定长缓冲区校验当前目录和派生文件。只读取插件请求的供应商条目，并用原生 JSON 解析器保留模型字段。索引包含原始键标记和顺序，Bun 因此能按原规则处理转义、重复键和对象原型。它保留上一次有效快照的打开句柄，只有接受了下一份有效目录才关闭旧句柄。缺失、损坏或不匹配的索引交回原读取路径。

当前试验只为 Go 成功写入的 Magpie 目录生成索引。既有目录可以继续由原读取器处理，直至下一次 Seed 或 Sync 发布索引。OpenCode 目录使用原路径。索引是可重建的本地缓存，模型目录和插件 init 协议沿用原格式。

## 在 Linux 复测

使用 Go 1.26.8 和 Bun 1.4.2。源版本为 `a18a51d00`，或原始四个源码文件仍匹配 `prepare.py` 中 SHA-256 的提交。`repo` 和 `exp` 指向持有本目录的仓库，原版源码和产物放在临时目录。

```sh
repo=$(git rev-parse --show-toplevel)
exp="$repo/build/lite/experiments/go-bun-catalog-index"
go_bin=/absolute/go
bun_bin=/absolute/bun
results=/absolute/new-trials
work=$(mktemp -d)
git -C "$repo" worktree add --detach "$work/src" a18a51d00
trap 'git -C "$repo" worktree remove --force "$work/src"; rm -r -- "$work"' EXIT
python3 -B "$exp/prepare.py" "$work/src" "$work/overlay" --gofmt "$(dirname "$go_bin")/gofmt"
gzip -dc "$work/src/internal/catalog/bundled/api.json.gz" > "$work/catalog.json"
cd "$work/src"
LITE_CATALOG_FIXTURE="$work/catalog.json" "$go_bin" test -p 2 -count=1 -v \
  -tags nogui,grpcnotrace -overlay "$work/overlay/overlay.json" ./internal/catalog ./internal/plugin \
  -run '^(TestLiteBunIndex.*|TestSyncHonorsContextLockWait|TestSyncIfMissingSkipsFetchWhenCacheAppearsWhileLocked)$'
timeout 6s "$bun_bin" "$exp/test-reader.mjs" "$work/overlay"
make -f Makefile.lite GO="$go_bin" lite-assets
CGO_ENABLED=0 "$go_bin" build -p 2 -buildvcs=false -trimpath -tags 'nogui packedassets grpcnotrace' \
  -ldflags '-s -w -X main.version=dev' -overlay "$work/overlay/overlay.json" -o "$work/magpie" .
python3 -B "$exp/compare.py" --repo "$work/src" --binary "$work/magpie" \
  --bun "$bun_bin" --out "$results"
```

`compare.py` 为同一 Go 二进制和同一 Bun 运行三组成对的 30 并发请求，复用现有两插件、四合成账号、慢读和完整 SSE 校验。每组都有独立的临时配置。索引组校验 Seed 实际发布了快照，以及采样的 Bun 进程采纳了对应目录，并记录发布和读取开销。已有采样器同时记录了启动阶段的 PSS，启动阶段没有采样时输出 `null`。可用 `--pairs 1 --concurrency 2` 做较小的真实运行检查。

定向检查覆盖原始键和重复键、无效更新保留上一份数据、旧文件句柄、并发原子发布、损坏修复及 FIFO 截止行为。用同一份 6,700,501 字节的目录生成的快照为 6,716,902 字节。已归档 Linux 三对负载的原始结果、发布与接受迹线，以及完整构建记录。[定向检查](checks.json) · [集成对照](../../../../docs/benchmarks/2026-12-03-linux/go-catalog-index/integrated/README.md)
