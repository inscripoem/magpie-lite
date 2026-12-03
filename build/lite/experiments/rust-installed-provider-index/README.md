# 已安装 B6 插件的模型目录索引对照

在 Linux 上对同一个 Rust 网关、同一个 Bun 和已安装的 FakeCo 包交错测试完整目录与按提供商读取。两边各用 Go 写入的两个合成账号，保留原版公开 ID 和 pin。数据流、账号范围、模型别名与刷新协议沿用已验证的 B6 候选。[资源和功能结果](../../../../docs/benchmarks/2026-12-03-linux/rust-installed-provider/indexed/README.md)

`prepare-pair.py` 验证 B6 半关闭宿主、Bun 1.4.2 和目录的 SHA-256，再复用已有索引生成器。两个启动器部署相同的改写宿主，仅用配置中的布尔值选择原 JSON 解析或索引读取。启动器验证临时配置路径、原宿主和改写宿主摘要，然后 `exec` 真正的 Bun。索引包含原始目录字节和校验过的条目偏移，缺失、损坏或不匹配时沿用原读法。快照的生成位于测量之外。[原读法及索引生命周期](../bun-catalog-index/README.md)

## 复现

先按[已安装提供商试验](../rust-installed-provider/README.md)构建 B6 Go 对照、Rust 候选、B6 传输快照，并生成包含原始 `logins.boot.json` 的 Go 功能报告。下面的路径指向这些本机产物。Rust 候选使用源码对应的 SHA，Bun、B6 宿主和原始目录使用脚本内锁定的摘要。[这次测量的输入摘要](measured-inputs.json)

```sh
repo="$PWD"
exp="$repo/build/lite/experiments/rust-installed-provider-index"
base="$repo/build/lite/experiments/rust-installed-provider"
work=$(mktemp -d)
bun_path=/absolute/bun
rust_gateway=/absolute/rust-gateway
go_gateway=/absolute/magpie-b6
rust_sha=$(sha256sum "$rust_gateway" | cut -d' ' -f1)
catalog=/absolute/b6/stock/catalog.json
b6_host=/absolute/b6/half-close/host.js
go_reference=/absolute/go-contract/result.json

python3 "$exp/prepare-pair.py" --repo "$repo" --host "$b6_host" \
  --catalog "$catalog" --bun "$bun_path" --out "$work/adapters"
"$bun_path" "$repo/build/lite/experiments/bun-catalog-index/test-lifecycle.mjs" \
  "$work/adapters/common/host.js"
for mode in raw indexed; do
  python3 -B "$exp/run-contract.py" --contract "$base/provider_differential.py" \
    --launcher "$work/adapters/$mode/fixture-bun" rust --repo "$repo" \
    --binary "$rust_gateway" --bun "$bun_path" --catalog "$catalog" --host "$b6_host" \
    --transport socket --reference "$go_reference" --off-oracle --full-account-models \
    --out "$work/contract-$mode"
done
python3 -B "$exp/compare.py" --repo "$repo" --measure "$base/compare.py" \
  --contract "$base/provider_differential.py" --reference "$go_reference" \
  --go "$go_gateway" --rust "$rust_gateway" --rust-sha256 "$rust_sha" --bun "$bun_path" \
  --catalog "$catalog" --host "$b6_host" --adapters "$work/adapters" --trials 3 --out "$work/paired"
python3 -B "$exp/verify.py" "$work/paired" --reference "$go_reference" --out "$work/verified.json"
```

比较器复用原负载和进程采样器。每轮 30 条同时请求，两个原版 pin 各 15 条，每条 4 MiB 文本，每读 16 KiB 暂停 5 ms。它验证完整 SSE、厂商收到的账号和模型，并用采样的 Bun PID 对照索引启用记录。`--smoke` 保留 30 个并发请求，缩短每条正文，适合在完整测量前核验接线。结果包括所有进程样本、独立的最大值和中位数、CPU 与请求延迟。测试范围为 Linux 无窗进程和合成账号。
