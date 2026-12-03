# Bun 默认 fetch 读取适配器实验

64 KiB 原生读取候选通过了协议和取消检查。30 并发的整进程峰值 PSS 中位数从 401.60 MiB 升到 422.86 MiB，因此产品继续使用当前读取方式。

两组使用同一个 Linux amd64 Lite CLI 和 Bun 1.4.2。候选用 `Readable.fromWeb` 读取宿主默认 fetch 的未锁定响应体，信用额度、帧格式和插件 API 照常。自定义 fetch、已锁定流和已消费主体仍走原有迭代。两个合成提供商交替接收请求，其中一个走默认宿主 fetch。Bun 的 HTTP→JS 接收回压阈值是 256 KiB，默认 ByteStream 缓冲可达 512 KiB 加一个系统页。这个实验缩小了原生适配器的读取缓冲。[宿主变换](../../../build/lite/experiments/bun-native-read/native64.patch) · [Bun 接收回压](https://github.com/oven-sh/bun/blob/744846f84/src/http/Signals.rs) · [原生适配器](https://github.com/oven-sh/bun/blob/744846f84/src/js/internal/streams/native-readable.ts)

5 与 30 并发各三轮，两组交替运行。每个响应约 4 MiB，共 1,024 个事件，客户端每读 16 KiB 暂停 5 ms。12 轮共 210 个响应全部验证了哈希、事件数和结束标志。表中内存与 CPU 是三轮中位数，尾延迟合并同组请求后取最近秩 P95。Bun 与整树的峰值可以出现在不同采样点。[整进程数据](bun-native-read.json)

| 并发 | 版本 | 整树峰值 PSS MiB | Bun 峰值 PSS MiB | 整树 CPU 秒 | Bun CPU 秒 | 总耗时 P95 ms | 首字节 P95 ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 当前宿主 | 228.20 | 106.30 | 2.54 | 0.19 | 1,671 | 65 |
| 5 | 候选 | 227.97 | 103.63 | 2.57 | 0.23 | 1,860 | 403 |
| 30 | 当前宿主 | 401.60 | 225.15 | 15.41 | 1.27 | 5,028 | 1,651 |
| 30 | 候选 | 422.86 | 240.03 | 15.90 | 1.28 | 4,767 | 1,444 |

单独的 30 并发诊断轮以 500 ms 周期采样 Bun。external 峰值为 118.92 → 100.93 MiB，arrayBuffers 峰值为 69.46 → 63.12 MiB，Bun 峰值 PSS 为 227.60 → 207.07 MiB。计数之间有重叠。这个诊断轮的 PSS 变化与主对照的中位数方向不同。[诊断整树数据](bun-native-read-diagnostic.json) · [对照计数](bun-native-read-control-counters.jsonl) · [候选计数](bun-native-read-candidate-counters.jsonl)

两组均通过 100 MiB 二进制和暂停后恢复的 SSE、429、截断、自定义与锁定 Web Stream、宿主取消。实际 Lite CLI 中的客户端断开也让上游在发完前结束，下一条请求正常完成。原始 JSON 中 `upstream` 和 `lite` 使用同一个 Lite 二进制。[正确性数据](bun-native-read-parity.json) · [版本、摘要与退出记录](bun-native-read-provenance.json)

## 复现

使用 Linux amd64、Bun 1.4.2 和内嵌同一版宿主源码的 Lite CLI。从仓库根目录运行，或通过 `LITE_BUN_REPO` 选择另一份检出。生成的启动器和结果保存在新工作目录。

```sh
repo=${LITE_BUN_REPO:-"$PWD"}
exp="$PWD/build/lite/experiments/bun-native-read"
cli="$repo/dist/magpie-lite-cli"
work=$(mktemp -d)
python3 -O "$exp/parity.py" --work "$work" --gateway "$cli" --bun bun
python3 "$exp/compare.py" "$cli" "$cli" \
  --bun "$work/control/bun" --lite-bun "$work/native64/bun" \
  --mixed-plugins --concurrency 5 30 --trials 3 --out "$work/main.json"
```

诊断组先运行 `python3 "$exp/prepare.py" --work "$work" --bun bun --diagnostic`，再比较 `diagnostic-control/bun` 和 `diagnostic-native64/bun`，参数用 `--concurrency 30 --trials 1`。计数保存在各启动器的 `samples` 目录。
