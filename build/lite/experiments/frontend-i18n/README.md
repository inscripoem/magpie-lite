# 前端词典构造的否定实验

把四种语言的词典改为首次访问时 JSON.parse 的版本没有降低这次完整页面的驻留成本。三对交错的 Linux Chromium 组件对照中，自然浏览器组 PSS 中位数从 **363.72 MB 升至 372.14 MB**。该候选不进入默认构建。正式资源、打包器和上游源码均未修改。

## 实际路径与兼容边界

上游 `i18n.js` 的四种非英文词典各有 6,005 个字符串键。`kernel.js` 的 `magpie.strings` 在每个内置插件注册时，对每种语言逐项执行 `k in to`，发现重复时记录错误并保留原值。六份内置 i18n 脚本在 app.js 之前加载。顶层语言 getter 因此也在 app.js 启动前全部触发，不能按用户当前选择的语言保持未构造状态。

实验把各词典保留为 JSON 字符串，首次读取一个语言时将 getter 替换为普通数据属性，返回普通对象。使用原 `kernel.js` 和六份原插件词典核对了全部词条、顺序、枚举、`in`、`Object.hasOwn`、`Object.assign`、属性定义与删除、structuredClone、重复键拒绝以及同步五语言切换。真实页面的语言切换和整段 Providers DOM 文字逐对相同。

初始语言属性的 descriptor 与上游不同，已明确保存，不能宣称完全透明。另一种 Proxy 思路还存在更直接的差异：原版 6,005 键的 `I18N.zh` 可以 structuredClone，外包一层无 trap 的 Proxy 后会抛 `DataCloneError`。两条路径都不满足直接采用的要求。

## 三对组件实测

完整的当前 Lite 资产从 ZIP 提取，原版/候选只差 `i18n.js`。使用相同 Chromium 156.0.8078.79、Playwright 1.62.1、1100×900 Providers 页面和仓库现有 API fixture，关闭原有 bird 动画，系统减弱动态效果开启。每轮建立全新的浏览器和临时 HOME，交错顺序为原版/候选、候选/原版、原版/候选。源码和 ZIP 由 [source-pins.json](source-pins.json)锁定。

| 指标 | 原版词典 | getter/JSON 词典 |
| --- | ---: | ---: |
| 三轮自然浏览器 PSS 中位数 | 363.72 MB | 372.14 MB |
| 全部自然样本最高 PSS | 365.29 MB | 372.87 MB |
| 自然 JS used heap 中位数 | 8.723 MB | 12.821 MB |
| 强制 GC 后的 JS used heap 中位数 | 7.426 MB | 7.471 MB |
| fixture 页面就绪中位数 | 1269.85 ms | 983.63 ms |

自然采样在页面就绪并等待两秒后进行，每轮三次，约间隔 200 ms。PSS 读取 `/proc/<pid>/smaps_rollup`，计入启动的 Chromium 完整后代与使用该轮私有 HOME 的重归属 crashpad helper；每轮共 11 个进程。采样前后检查成员、PID 出生时间及映像。Node 控制进程、Go 网关、Bun 插件宿主均不在这个组件数据中。其数值不能当作原生 WebView 或整棵 Magpie 应用树的占用。

强制 GC 在自然 PSS 窗口之后单独执行，只记录 retained JS heap 诊断，没有用它模拟正常运行时内存。页面就绪用 Playwright 本地 API fixture 测量，包含脚本加载和渲染；三个样本之间有明显波动，不据此断言启动更快。所有浏览器及已归属 helper 在结束后已退出，临时 HOME 已删除；脚本未记录是否曾需要给已知 helper 发送定向 SIGTERM，不作全部自然退出的声明。

[原始运行](evidence/2026-12-03/result.json)、[逐轮复算](evidence/2026-12-03/summary.json)、[准备与语义核对](evidence/2026-12-03/prepared.json)、[清理守卫与 Proxy 反例](evidence/2026-12-03/cleanup-and-proxy-checks.json)均已保留。

## 复现

需要 Linux、仓库锁定的 Playwright 和系统 `/usr/bin/chromium`。先按 Lite 配方生成 `internal/gui/assets.zip`。输出目录均必须尚不存在，运行期间不要并行其他本机浏览器或资源负载。

```sh
repo="$PWD"
exp="$repo/build/lite/experiments/frontend-i18n"
work=$(mktemp -d)
node "$exp/prepare.cjs" "$repo" "$repo/internal/gui/assets.zip" "$work/prepared"
node "$exp/measure.cjs" "$repo" "$work/prepared" "$work/measured"
python3 "$exp/summarize.py" "$work/measured/result.json" "$work/summary.json"
```

实际执行的测量脚本为 [measure-measured.cjs.txt](evidence/2026-12-03/measure-measured.cjs.txt)。测量结束后，当前重现脚本仅修正了一条异常清理分支，让提前消失的根 PID 不进入清理集合；该分支不改变成功采样，未重复三对计时。测量源码与当前源码摘要、错误分支的 red/green 结果均记录在清理核对文件中。源文件与证据摘要见 [sources.json](evidence/2026-12-03/sources.json)和 [SHA256SUMS](evidence/2026-12-03/SHA256SUMS)。

本轮只否定这个词典构造方式，不对其他前端加载方案下结论。后续若探索新的加载方式，应单独验证插件注册、同步切语言和对象语义，并重新测量实际页面。
