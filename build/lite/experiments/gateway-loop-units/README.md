# 防循环单元缓冲复用试验

Go 网关把输出拆成单元来识别循环。这个候选只在 `unitRun` 内复用单元缓冲，并直接检查末尾是否构成词。需要交给调用方的报错引文和连续重复的词仍独立保存。SSE 解码、插件数据传输、路由、循环阈值与判定路径都沿原版实现。此目录提供独立的实验 overlay。[实际配对结果](../../../../docs/benchmarks/2026-12-03-linux/gateway-loop-units/README.md)

用 Linux amd64 上的 Go 1.26.8 和 Bun 1.4.2，从仓库根运行。准备脚本核对原生产文件和较早的逐次比较夹具，生成候选和只带测试的原版 overlay。测试用原始网关循环入口覆盖各协议、取消、重试和长期正常回复。两个二进制的负载都使用默认分帧。

```sh
exp="$PWD/build/lite/experiments/gateway-loop-units"
work=$(mktemp -d)
bun=/absolute/path/to/bun
export PATH="$(dirname "$bun"):$PATH"
python3 -B "$exp/prepare.py" "$PWD" "$work/overlay"

tests='^Test(LiteLoop|LoopGuard|LoopEnds|LoopLongCycle|ReasoningLoopIsAskedAgain|LoopAfterTextIsNotAskedAgain|LongReplyThatDoesNotLoopGoesThrough)'
tags='nogui packedassets grpcnotrace'
CGO_ENABLED=0 go test -p 2 -count=1 -tags "$tags" -overlay "$work/overlay/red-overlay.json" \
  -run '^TestLiteLoopUnitStorageAllocations$' -json ./internal/gateway > "$work/red.jsonl"
CGO_ENABLED=0 go test -p 2 -count=1 -tags "$tags" -overlay "$work/overlay/overlay.json" \
  -run "$tests" -json ./internal/gateway > "$work/ordinary.jsonl"
CGO_ENABLED=1 go test -p 2 -race -count=1 -tags "$tags" -overlay "$work/overlay/overlay.json" \
  -run "$tests" -json ./internal/gateway > "$work/race.jsonl"
```

第一条 Go 测试预期只有分配断言失败。资源测量复用原来的两个合成 Bun 插件、真实插件宿主、1,024 个事件及结束标记。按构建交替跑三个配对，客户端每读 16 KiB 停 5 ms，堆剖析在资源采样结束后获取。

```sh
CGO_ENABLED=0 go build -p 2 -buildvcs=false -trimpath -tags "$tags" \
  -ldflags '-s -w -X main.version=dev' -o "$work/magpie-baseline" .
CGO_ENABLED=0 go build -p 2 -buildvcs=false -trimpath -tags "$tags" \
  -ldflags '-s -w -X main.version=dev' -overlay "$work/overlay/overlay.json" -o "$work/magpie-candidate" .
python3 -B "$work/overlay/measure.py" "$work/magpie-candidate" --compare-to "$work/magpie-baseline" \
  --bun "$bun" --transfer control --concurrency 30 5 --trials 3 \
  --out "$work/paired.json" --heap-dir "$work/heaps"
python3 -B "$exp/summarize.py" "$work/paired.json" "$work/heaps" > "$work/stages.json"
```
