# 保持资源原字节的 ZIP 压缩对照

这个 Linux 微实验不删除或改写任何页面、插画、动画、字体或供应商图标。它从一份已有 `assetpack` ZIP 重建三个标准 ZIP，并逐项核对原名称、顺序、大小、SHA-256 和全部解包字节。默认模式还要求整个 ZIP 与输入逐字节相同，防止把不同前端版本的差别记成压缩收益。最初的实验不改打包器，后续 Lite-only 补丁的实际核验见下文。

- `default` 保留原方法，使用 Go 的默认 Deflate。
- `best` 保留原方法，Deflate 使用 `BestCompression`，构建时重用压缩器。
- `best-png` 还对原先 Store 的 PNG 使用同样的 Deflate。

`inventory.py` 冻结输入 ZIP，记录资源清单、打包源码摘要、工作区修改状态及提供的二进制 Go buildinfo。现存产物可能来自旧提交或脏工作区，不能称作当前 `HEAD` 的构建。它检查二进制是否包含这份完全相同的 ZIP。Bun 是上游按需另下载的插件运行时，单独记账，不加入应用二进制体积。

## 运行

使用仓库要求的 Go 1.26.8，输出位置必须是一个新目录。所有应用数据保持不变，无需启动网关或浏览器。下面的三个路径指向本机已有产物。

```sh
repo="$PWD"
exp="$repo/build/lite/experiments/package-resources"
go_path=/absolute/go
bun_path=/absolute/bun
work=/absolute/new-experiment-directory

python3 -B "$exp/inventory.py" --repo "$repo" \
  --input "$repo/internal/gui/assets.zip" --out "$work" --go "$go_path" \
  --binary "$repo/dist/magpie-lite-cli" --bun "$bun_path"
"$go_path" build -o "$work/probe" "$exp/main.go"
input_sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["input"]["sha256"])' "$work/inputs.json")
"$work/probe" -input "$work/input.zip" -sha256 "$input_sha" \
  -out "$work/results" -trials 3 -decode-trials 12
```

传入 `-trials 0 -decode-trials 0` 只生成和核验三种归档，不记录计时。正式计时需等待其他本机浏览器、测试和资源负载结束，三个模式逐轮交错顺序。生成时间不包含读取输入或 Go 编译，构建时已将原始资源加载到内存。压缩器池和解码器池由 Go 标准库和实验复用。

解码测量用与 `packedAssets` 相同的固定大小字节分配和 `archive/zip` 读取方式，一次读取全部资源，记录当前进程 CPU、墙钟、总分配字节和分配次数。每次样本前调用 Go GC，GC 本身在测量外。它不是应用启动、浏览器解析或整程序峰值内存测试，也不预测用户只访问一页时的开销。输入与生成 ZIP 都留在内存。`report.json` 的原始样本和输入清单是结果依据。

## 2026-12-03 的恢复版前端结果

输入来自保留原版 reduced-motion 静态点阵及双栏布局的独立 ZIP，SHA-256 为 `a8f2728b1d3fbf7aba0e639d493cdaa25425e13c17ed357116b3f9f8cd9b8e62`，409 个文件、3,574,131 B，解包后 10,750,761 B。原版资源树和正式打包器没有被本实验修改。[输入、全部条目与原始样本](evidence/2026-12-03)

| 模式 | ZIP 大小 | 减少字节 | 压缩 CPU 中位数 | 全部解码 CPU 中位数 | 解码总分配中位数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| default | 3,574,131 B | 0 | 274.43 ms | 55.14 ms | 11,677,232 B |
| best | 3,546,863 B | 27,268 | 451.79 ms | 53.82 ms | 11,677,064 B |
| best-png | 3,541,264 B | 32,867 | 473.90 ms | 55.94 ms | 11,681,744 B |

每种模式三次压缩和十二次全量解码，顺序逐轮反转。所有归档严格保留每项名称、顺序、大小、SHA-256 和解包字节；重复压缩逐字节一致。default 的整个 ZIP 与原输入逐字节一致。解码的小幅计时差异只是这次微实验的结果，没有统计显著性或整程序变快的结论。

BestCompression 减少 ZIP 的约 0.763%，本轮纯内存编码需要约多 177 ms CPU。换算现存旧 CLI 的 94,040,226 B，仅相当约 0.0290% 的文件大小；这是比例换算，没有重新构建两个 CLI 测真实文件差额。PNG 再压缩仅比 best 多省 5,599 B，增加解码分配与工作，不建议采用。初轮微实验保留默认打包路径。

现存 CLI 的 Go buildinfo 为 Go 1.26.8、`nogui,packedassets,grpcnotrace`、`eed6e9a5f865a1e21708116027dff3a2ea588a30` 且 `vcs.modified=true`。它包含此前 3,572,521 B 的旧 Lite ZIP，未包含本次恢复版。现存原生 Linux 文件为 104,512,784 B，tags 为 `production,gtk3,packedassets,grpcnotrace`，buildinfo 没有 VCS 提交，不能视作同版配对。Bun 1.4.2 的本机文件 79,500,640 B 单独记录，不是应用二进制的一部分。

旧 CLI 的 ELF 文件占用主要来自 `.text` 44,306,417 B、`.gopclntab` 28,802,196 B、`.rodata` 10,728,441 B 和 `.noptrdata` 9,427,169 B。ZIP 位于 `.noptrdata`。约 34 MB 的 BSS 是 `NOBITS`，没有对应文件内容，也不能直接推断常驻内存。削减剩余静态插画或图标对这个体积账本的帮助很小；原版前端复用和运行时架构仍是后续工作的重点。

## Lite 打包器的实际补丁核验

[`packProfile`](../../../assetpack/main.go) 的 Lite 分支为 `zip.Deflate` 注册 `BestCompression`，每个 ZIP 局部复用一个 `flate.Writer`。PNG 及其他原先 Store 的文件保留 Store。普通完整 profile 沿用 Go 的默认压缩器，未注册新压缩器。

Go 1.26.8 的 `archive/zip.Writer.CreateHeader` 先通过 `prepare` 关闭上一成员，`fileWriter.close` 先关闭压缩器才写数据描述符。`zip.Writer.Close` 关闭最后一个成员。调用链中的文件按顺序写入，所以在下一次请求压缩器时 `Reset` 已关闭的 writer 安全；没有全局池或新增并发。[实际补丁的来源、完整验证和原始计时](evidence/production-2026-12-03)

同一原始资源树实际运行补丁前后的 `assetpack` 后，Lite ZIP 从 3,574,131 B 减至 **3,546,863 B**，SHA-256 为 `741af8f9ceaa6070b6304279ab19b40369d2ef52fdac6e82a07fc3316aa9a5d9`。它与初轮实验的 best 归档逐字节相同。409 个条目的名称、顺序、原始大小、CRC、压缩方法和其他内容元数据全部相同，全部解包字节相同；29 个 PNG 仍是 Store。普通完整 profile 前后整个 ZIP 逐字节相同，为 6,899,575 B、SHA-256 `73d45a7ac65e1a450263627db9a119868290a3cee864db93d731fc767615e9f3`。

实际生产打包器的三个交错进程配对包含进程启动、读取原始资源、Lite 资源变换和 ZIP 文件写入，不包含 Go 编译或 fsync。按 Linux `wait4` 取得每个子进程的资源用量。

| 实际进程 | CPU 中位数 | 墙钟中位数 | 子进程峰值 RSS 中位数 |
| --- | ---: | ---: | ---: |
| 补丁前 | 353.015 ms | 346.965 ms | 13,184 KiB |
| 补丁后 | 700.080 ms | 687.929 ms | 13,184 KiB |

这次完整打包多用约 **347 ms 构建 CPU**。它与前面的纯内存编码测量边界不同，不是应用或浏览器的运行开销。六个实际输出的 ZIP 均通过固定 SHA 校验。已有 `build/assetpack` 整包的三项测试及 `go vet ./build/assetpack` 在临时 HOME、固定 Go 缓存中通过，没有失败或跳过，没有新增镜像实现的测试。

生产补丁的内容重放可使用已冻结的旧 `main.go` 作 Go overlay，保持工作区不变。先核对 `source-lock.json` 中的源码摘要，再在仓库根目录运行；`production_work` 是本机新临时目录，`go_path` 沿用上文的 Go 路径。

```sh
production_work=$(mktemp -d)
python3 - "$PWD" "$production_work/overlay.json" <<'PY'
import json, pathlib, sys
repo = pathlib.Path(sys.argv[1])
old = repo / "build/lite/experiments/package-resources/evidence/production-2026-12-03/main-before.go.txt"
pathlib.Path(sys.argv[2]).write_text(json.dumps({"Replace": {str(repo / "build/assetpack/main.go"): str(old)}}))
PY
"$go_path" build -overlay "$production_work/overlay.json" -o "$production_work/before" ./build/assetpack
"$go_path" build -o "$production_work/after" ./build/assetpack
"$production_work/before" internal/gui/assets "$production_work/lite-before.zip" --lite
"$production_work/after" internal/gui/assets "$production_work/lite-after.zip" --lite
"$production_work/before" internal/gui/assets "$production_work/full-before.zip"
"$production_work/after" internal/gui/assets "$production_work/full-after.zip"
cmp "$production_work/full-before.zip" "$production_work/full-after.zip"
sha256sum "$production_work/lite-before.zip" "$production_work/lite-after.zip"
```
