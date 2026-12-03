# 模型目录按提供商读取

生成器从完整 Models.dev JSON 记录各提供商值的字节范围，用原 Bun JSON 解析逐一核对 326 个提供商的全部字段。原 JSON 及快照都保持完整。宿主以固定缓冲区核对源文件和私有快照的摘要，再读取当前需要的供应商。缺失、损坏或不匹配的索引交回原 JSON 读取路径。有效换代后才释放旧快照。[实测摘要](measured-pins.json)

同一个隔离 Rust 夹具在两个模式下使用相同的 Bun 可执行文件、宿主脚本和目录。索引模式在临时 HOME 中生成内容为 `1` 加换行的 `catalog-indexed.fixture`。启动器记录实际接受索引的 Bun PID，与资源采样核对。[构建、配对和核验](../rust-native-roster/README.md)

`test-lifecycle.mjs` 接收生成的 `host.js` 路径。该测试覆盖重复键、原型行为、失败更新保留旧快照、同一更新时间重试、空目录和索引完整性回退。准备目录在运行期间保持私有且不可变。

## 在当前 Go 网关上复测

在仓库根目录使用 Go 1.26.8、Bun 1.4.2、Python 3.12 和 Linux 的 `/proc`。两个启动入口核对真实 Go 写出的宿主文件和目录副本，然后执行同一份适配后的 Bun 宿主。文件名选择目录读取方式。试验只接受由基准创建的临时 HOME 和环回供应商。

```sh
work=$(mktemp -d)
exp="$PWD/build/lite/experiments/bun-catalog-index"
bun_path=/absolute/bun
make -f Makefile.lite lite-assets
CGO_ENABLED=0 go build -buildvcs=false -trimpath \
  -tags 'nogui packedassets grpcnotrace' -ldflags '-s -w -X main.version=dev' \
  -o "$work/magpie" .
gzip -dc internal/catalog/bundled/api.json.gz > "$work/catalog.json"
"$bun_path" "$exp/prepare-host.mjs" "$PWD/internal/plugin/host.js" \
  4c085e3d048aec12e2355ab3ef209105d11fd77cd87eb10297b5663e3e0d2420 \
  "$work/catalog.json" "$work/adapter" "$bun_path"
install -m 700 "$exp/go-fixture-bun.py" "$work/adapter/go-bun-control"
install -m 700 "$exp/go-fixture-bun.py" "$work/adapter/go-bun-indexed"
python3 build/lite/benchmark.py "$work/magpie" "$work/magpie" \
  --bun "$work/adapter/go-bun-control" --lite-bun "$work/adapter/go-bun-indexed" \
  --mixed-plugins --trials 3 --concurrency 30 --out "$work/go-paired.json"
```

将 `$work/adapter/go-starts.jsonl` 中的进程 PID 与 `$work/adapter/indexed.jsonl` 核对，索引开启的启动记录各有一次匹配。`go-paired.json` 中 `upstream` 为原目录读取，`lite` 为按需读取，两侧使用同一 Go 二进制。[实测](../../../../docs/benchmarks/2026-12-03-linux/go-catalog-index/README.md)
