# Unicode 账号键差分

锁定 Go 1.26.8 的程序报告 Unicode 15.0.0，锁定 Rust 1.100.1 的程序报告 Unicode 18.0.0。遍历全部 1,112,064 个 Unicode 标量后，两边的 25 个空白码点相同。Go 有 1,433 个简单小写映射，Rust 有 1,508 个。75 个差异全部是 Go 保留原码点、Rust 转为较新定义的小写字母。生成的校正包含 27 个连续区间，针对实际使用的 Rust Unicode 版本设有编译时检查。[差分实现](compare.py) [生成的校正](go_unicode.rs)

b6 的 `LoginID` 使用归一化账号名查找同 `agent` 的第一条旧记录。无可用旧 ID 时对 `magpie login\n`、agent、换行和归一化账号名求 SHA-256，取前 8 字节。`U+1C89` 的 `fakeco` 回退 ID 在 Go 是 `5f3e546c3d65af22`，在原 Rust 试验是 `78bb450e81b9188b`。原 Rust 也会把该字符和 `U+1C8A` 归为同一账号名，可能选中本该只匹配后者的旧记录。`verify-lookup.py` 从 b6 取原版 Go 函数，从锁定的候选取 `public_id`，用内存合成记录检查这两条差异和保留旧 ID 等行为。[b6 `LoginID`](https://github.com/yetone/magpie/blob/b6c843dbad7029f16d0d74a994b7c490b2299e10/internal/provider/logins.go#L193-L215) [b6 `accountKey`](https://github.com/yetone/magpie/blob/b6c843dbad7029f16d0d74a994b7c490b2299e10/internal/provider/proxy.go#L151-L153)

## 复现

在仓库根目录使用 Go 1.26.8、Rust 1.100.1 和 Python 3.12。按已存档的 9332f290 试验生成包含 `pins.rs` 的候选源码目录，将路径赋给 `$base`。差分程序校验单个标量，也用每个标量分别包住混合账号名，核对完整的 TrimSpace 和简单小写链。校正生成后再次遍历全部标量。[原候选生成](../rust-installed-provider/README.md)

```sh
exp="$PWD/build/lite/experiments/account-key-unicode"
work=$(mktemp -d)
base=/absolute/measured-installed-provider-src
python3 "$exp/compare.py" --out "$work/unicode.json" --overrides "$work/go_unicode.rs"
cmp "$work/go_unicode.rs" "$exp/go_unicode.rs"
python3 "$exp/apply.py" "$base" "$work/candidate"
python3 "$exp/verify-lookup.py" "$base" "$work/candidate" --out "$work/lookup.json"
```

`apply.py` 核对原测量的每个生成文件，包括 `pins.rs` 的 SHA-256 `f57cd8f16d722211fc377ef6a9b3abbe52f3c204db75020c6d8783eb6c9604b9`。它在新目录生成校正候选，保留 `pins.rs` 的原始字节。原测量和产品构建仍使用各自的源码。这组验收覆盖 Unicode 归一化与账号 ID 查找，原生 UI、插件生态和并发资源分别验收。工具链 Unicode 版本调整时，重新生成并核对校正。[校正入口](apply.py) [已存档基准摘要](../../../../docs/benchmarks/2026-12-03-linux/rust-installed-provider/gateway-source-hashes.json)
