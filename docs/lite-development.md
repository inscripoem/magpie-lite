# 构建与维护 Magpie Lite

这是开发中的低资源发行版，还没有完成三平台、全功能及全部插件的兼容验收。实现战略与参考项目见 [lite-strategy.md](lite-strategy.md)。当前兼容基线和允许的源码差异在 [`lite-upstream.json`](../lite-upstream.json)；测量结果单独记录，不能用源码相同代替行为验证。

## 构建

需要 `go.mod` 指定的 Go、Python 3 和 GNU Make。插件验证使用 `internal/plugin/bun.go` 的 `BunVersion`，当前为 Bun 1.4.2。不要将系统中的同名程序误认为 Go 编译器，可通过 `GO=/absolute/path/to/go` 指定。

```sh
# 默认是完整原生程序。在对应操作系统上构建。
make -f Makefile.lite GO=go

# 明确选择无原生窗口的 CLI + 网关 + 浏览器 UI。
make -f Makefile.lite GO=go lite-cli

# Linux：可选地为已构建的 CLI 生成可重现下载包。
make -f Makefile.lite GO=go lite-cli-tar
```

原生目标委托给上游的 macOS app、Linux release-linux、Windows release-windows 配方，保留 macOS Go 页释放 overlay、Windows console launcher、ConPTY、原生窗口和托盘等构建行为。CLI 也保留 macOS runtime overlay，Windows CLI 同样打包 ConPTY。Linux 需要 GTK 3 与 WebKitGTK 4.1 的开发包。原生产物名仍沿用上游；CLI 产物是 `dist/magpie-lite-cli`，Windows 带 `.exe` 后缀。默认开发版本不用于发布。

Linux 的 `lite-cli-tar` 仅生成额外的 `tar.gz` 下载格式，并在发布本地文件前验证解包内容和执行权限；它保留现有 raw 产物及更新方式，不减少解包后的安装大小或运行内存。[使用方式和实测](../build/lite/README-cli-download.md)

Lite 在生成 `internal/gui/assets.zip` 时移除装饰性演示媒体和播放器，并对导航与会话索引使用小范围的动态效果变换。正式页面复用原版布局、静态插画和控件，会话索引走原版减弱动态的绘图分支，保留进度条等基础过渡。原始资源树保留，变换锚点变化时打包失败并要求重新审查。直接 `go build` 或上游普通配方仍使用原版资源，不能称作已验证的 Lite 发布构建。

Lite ZIP 使用标准 Deflate 的最高压缩级别，在单次构建中复用压缩器。资源名称、顺序、解包字节与媒体存储方法保持一致。[压缩与包体账本](../build/lite/experiments/package-resources/README.md)记录收益、构建 CPU 和完整读回核验。

## 验证

```sh
go mod download
python3 build/lite/compat.py check
python3 -m unittest discover -s build/lite -p 'test_*.py'
python3 build/lite/verify.py --go /path/to/go --bun /path/to/bun
```

测试 runner 使用临时 HOME，固定原有 Go 缓存，移除继承的凭据、代理、agent 路径和 npm 配置，设定文件创建权限；Linux 下回收 fixture 遗留的孤儿进程。完整 JSON 日志、失败及跳过清单位于 `dist/checks/go/`。跳过不计为通过。完整测试一次只运行一份；性能测试在正确性测试结束后单独运行。

Linux 上若隔离后的 Pi 安装无法联网，可以先运行 `python3 build/lite/prepare_pi.py --bun /path/to/bun`。它在单独的临时 HOME 内使用上游冻结的 `bun.lock`、禁用安装脚本，只为上游私有测试缓存准备依赖；仅此准备步骤继承网络代理，不继承服务商凭据或 npm 配置。之后再运行隔离测试，Pi 检查应实际执行，不能将安装超时导致的 skip 计作插件兼容通过。

`--production-flow` 额外执行上游真实宿主的 100 MiB 普通流、SSE 及暂停后继续读取检查；`make -f Makefile.lite lite-check` 包含这些检查并要求找到 Bun。`--race` 可与 `--run` 配合检查插件的并发、流控与取消。显式 `--overlay /path/to/overlay.json` 用于隔离的 Go 热点实验，报告记录实际命令；overlay 通过不代表默认源码已采用该候选。

打包资源需要两种浏览器引擎、五种语言及桌面/窄屏验证：

```sh
make -f Makefile.lite lite-assets
npm ci --ignore-scripts --prefix build/lite
(cd build/lite && npx --no-install playwright install --with-deps chromium webkit)
python3 -c 'import zipfile; zipfile.ZipFile("internal/gui/assets.zip").extractall("dist/lite-assets")'
export LITE_ASSETS="$PWD/dist/lite-assets/assets"
export LITE_VISUAL_ARTIFACTS="$PWD/dist/checks/ui-visual"
node --test build/lite/package-browser.test.cjs
BROWSER=webkit node --test build/lite/package-browser.test.cjs
```

会话索引检查以未修改的原版减弱动态页面为对照，在同一浏览器引擎逐像素核对静态画布和布局尺寸，并检查稳定页面没有持续绘图循环、进度更新与键盘导航仍正常。截图随 `dist/checks` 保存。

原版二进制必须来自锁定提交，使用相同 Go、tags、编译参数及平台。分别构建原版和 Lite 后：

```sh
python3 build/lite/roundtrip.py /path/to/original /path/to/lite
python3 build/lite/webdav_roundtrip.py /path/to/original /path/to/lite --rclone /path/to/rclone
# Linux 的真实进程树对照；包含 Go 与真正的 Bun 插件宿主。
python3 build/lite/benchmark.py /path/to/original /path/to/lite \
  --bun /path/to/bun --out dist/checks/resources.json
```

往返工具使用合成设置、模型、headers、多 key、插件选项及 OAuth 凭据，通过真实加密备份和恢复命令双向往返。它目前没有覆盖全部历史数据、同步后端、真实供应商登录或插件组合。资源工具保持本地请求用量功能的默认配置，三轮、5/30 并发、本地 fixture 插件、三个账号、每请求 4 MiB 流及慢消费者，逐流验证内容 hash 和结束标记。`noStats` 是匿名遥测偏好，**不是本地用量统计开关**；`--no-stats` 可显式设定该偏好，而所有实验都通过 `DO_NOT_TRACK` 禁用外部遥测。记录完整进程树 RSS/PSS、CPU、启动与各请求延迟。它测量无原生窗口的配置，不能推断桌面 WebView 或其他操作系统的数据。已有数据与限制见 [Linux 开发报告](benchmarks/2026-12-03-linux/README.md)。

WebDAV 工具在回环地址上启动临时 rclone 服务，使用真实 CLI 加入同步、双向修改语言和 Unicode 供应商名称。每端读取对端写入的加密数据并保留自己的 Lightweight 设置。运行两遍分别让原版、Lite 创建远端文件。该流程只使用合成账号和临时数据，Linux CI 会执行它。

S3 和 GitHub 也用相同的原版/Lite 二进制在本机完成加密交换。S3 检查 SigV4 与 ETag，GitHub 检查本地仓库中的实际提交。三平台 CI 执行 S3 检查，Linux CI 还执行 GitHub 检查。[运行方式和覆盖范围](../build/lite/README-sync-fixtures.md)。

`--settle-seconds 60` 另外记录负载结束后每十秒内的空闲指标。`bun-memory.mjs` 是可选的诊断 preload，仅向显式 `LITE_BUN_MEMORY_LOG` 路径写计数；可用 `LITE_BUN_FORCE_GC_AFTER_MS` 做一次强制 GC 实验。它不进入发布包，也不应在未声明插桩的性能对照中启用。宿主已有 preload 必须保留，新 preload 放在 `bun run` 之后；先做小程序预检，确认日志确实产生，再采集应用数据。

默认构建使用 Go 和 Bun。Linux 的 Rust 候选复用实际 Bun 插件加载，在同一二进制验证了普通插件账号双向回读与 Chat 差分。该候选与一个可见 Providers 窗口一起跑 30 并发，开启账号持久化的三轮峰值 PSS 中位数为 104.21 MB，最高 113.69 MB。完整桌面、全部插件与完整同步仍需要在正式候选上验收。[同一二进制的实测与复现](benchmarks/2026-12-03-linux/rust-native-roster/persistence-paired/README.md) · [Go 目录索引对照](benchmarks/2026-12-03-linux/go-catalog-index/integrated/README.md)

Boa 0.21.0 的官方 Web 运行时空闲组件在 Linux 三轮的峰值 PSS 中位数为 15.04 MB，空 Bun 1.4.2 为 19.76 MB，但功能并不等价：原始宿主加载缺少 Node 内建模块，实际响应也没有流式读取接口。此结果既不能推算完整兼容宿主的内存或包体积，也不能据此替换 Bun。[构建、原始结果与重放](../build/lite/experiments/boa-host-probe/README.md)

Go 网关的裸错误输出缓冲复用虽减少局部分配，但在原 Go/Bun 宿主的八对 Linux 无窗 30 并发测试中，五对的峰值 PSS 更高，配对差中位数增加 4.47 MB，合并尾延迟也变差。480 条负载流全部校验通过；该候选没有合入生产。[八对完整结果及校验](../build/lite/experiments/go-runtime-hotspot/evidence/2026-12-03/README.md)

另一个 Linux 候选连接上游 B6 的已安装插件，严格保留 Go 原始公开账号 ID 和 pin，并核对模型完整字段、显式刷新、模型别名与错误路由。单个已安装插件、两个账号的 30 并发无窗配对使用同一 Rust 二进制，原目录峰值 PSS 中位数为 108.29 MB，按提供商读取目录后为 84.73 MB，最高 91.53 MB，首字节 P95 增加约 217 ms。两组 180 条流的正文、事件和实际凭证均通过校验，索引生成位于负载采样外。[已安装插件与原版 ID](benchmarks/2026-12-03-linux/rust-installed-provider/README.md) · [目录索引的资源与功能对照](benchmarks/2026-12-03-linux/rust-installed-provider/indexed/README.md)

后续受限 Rust 候选让原样上游测试插件 FakeCo 与 RenewCo 共用一个 Bun 宿主，并对四个原版账号、模型列表和真实 OAuth 刷新做 Go 差分。续期被拒绝时发现缺失账号失效标记及错误消息修饰；新候选修复了这两个具体差异，并重跑分帧和套接字成功场景。该版本尚未进行 30 并发资源测试，也没有完成全部插件、错误路径或迁移兼容。[双插件对照](checks/2026-12-03/rust-multiple-installed/README.md) · [拒绝路径红绿测试](checks/2026-12-03/rust-rejected-signin/README.md)

macOS 的两个仓库插件、四个合成账号与可见 Python/Tk 名单窗口已完成独立的原目录/索引目录配对。30 并发的采样 footprint 峰值中位数为 125.65 → 124.15 MB，Bun 闲时降低约 13 MB，短暂负载峰值仍未达到稳定 100 MB。该窗口用于拆分运行时成本，完整原版前端另需合测；footprint 与 Linux PSS 含义不同。[原始配对、时钟校验与尖峰定位](checks/2026-12-03/rust-macos-native30-catalog-pair/README.md)

账号键的 Unicode 差分发现 Go 与 Rust 工具链的大小写表不同。独立校正覆盖层通过全部标量、原版 ID 查找及已安装插件的三种功能路径。新二进制随后在 Linux 单个已安装插件的无窗 30 并发中测得峰值 PSS 中位 87.71 MB、最高 91.10 MB；同组分配器对照的立即 purge 反而增加峰值，保留原设置。已有 84.73 MB 结果继续绑定原测量版本，两次差值不归因于 Unicode 修正。[校正及证据](checks/2026-12-03/account-key-unicode/README.md) · [新二进制资源与分配器对照](../build/lite/experiments/bun-allocator/README.md)

在 Ubuntu、macOS 和 Windows 上，合成候选两种传输均通过无窗进程验收，覆盖流式截断与取消、非流式 Chat 差分，以及账号持久化重启与备份。三平台以两份实际 Go 正例为 Chat 对照，并对隔离的 Go 格式账号文件执行真实 Bun 派发。[三平台核验](checks/2026-12-03/rust-composed-platform-47044801085.json)

CI 的 `Lite compatibility` 工作流配置了三平台构建、源码差异检查、二进制往返及两种浏览器引擎；继承的 `Test` 工作流保留上游测试。`c2fcecd979d96b364fdda4ca6727f9e07ca4414f` 的[三平台实际运行](https://github.com/inscripoem/magpie-lite/actions/runs/46995013322)已全部成功，[步骤记录与边界](checks/2026-12-03/README.md)已保存。它不替代全量上游测试或原生窗口行为验证，后续提交仍需检查对应运行。

Windows 从托盘启动时只预备面板，收到打开请求才建立主窗口。显式主窗口和最小化接力恢复走启动时创建路径。[Windows 资源对照](checks/2026-12-03/windows-main-startup-47022165123.json)记录了托盘启动时的峰值和请求耗时。Linux 从托盘启动时预备面板，主窗口按需创建。直接启动主窗口时，面板在需要时创建。设备已打开过面板、托盘点击打开面板且 Lightweight 关闭时，会在启动就绪后预热。[原生窗口验收与资源对照](../build/lite/README-native.md)使用独立 Xvfb/D-Bus，分别测量真实窗口行为、草稿生命周期和带 WebKit 的整进程树。`benchmark.py --mixed-plugins` 核对两个实际参与请求的提供商插件。AX 内容就绪时间与资源采样分开运行。

合入 Windows 主窗口按需创建的 `ad728fb3` 已通过三平台打包验证和 AppKit、WebView2 窗口检查。三平台均通过加密备份与本地 S3 交换。Linux 另外覆盖 WebDAV、GitHub fixture 及中英文原生窗口。原生检查和保留的上游套件各有独立报告。[打包回归](checks/2026-12-03/default-runtime-47024700761.json) · [原生窗口](checks/2026-12-03/native-platform-47024734246.json)

`ad728fb3` 的继承套件 8 个任务全部通过。加入正文引用释放的 `15f6a7bc6` 也通过了三平台打包与兼容验证。[继承套件](https://github.com/inscripoem/magpie-lite/actions/runs/47024700713) · [正文引用修复的三平台运行](https://github.com/inscripoem/magpie-lite/actions/runs/47028833616)

## 跟进上游

```sh
git fetch --no-tags upstream main
python3 build/lite/compat.py changes upstream/main > upstream-changes.json
python3 build/lite/upstream_trial.py upstream/main > upstream-trial.json
```

`Lite upstream change report` 手动工作流也生成这两份报告。变更报告列出锁定提交到目标提交的运行时契约和其他文件变化。试合并报告使用 Git 的 `merge-tree --write-tree` 对已提交的 Lite 与上游对象进行三方合并，记录输入提交 ID、两侧都改过的路径、冲突文件和候选树 ID。合并干净时，对照候选树内实际文件的 SHA-256，区分仍匹配已审查摘要的 Lite 补丁和需重新审查的差异。两个命令都可以离线运行，使用已获取的对象。

`Lite upstream behavior trial` 手动工作流接受同一份报告的 Lite 提交、上游提交和候选树，在隔离 worktree 中验证插件模型重载、asked-only 搜索、认证保存失败、账号权限和 `cardHide` 等已识别行为。检查器要求 11 个命名测试和 5 个包各自实际通过，并拒绝所选测试的跳过子项；原始 Go 事件及 Bun 版本随产物保存。测试名称或上游 Bun 版本变化时需要先审阅并更新工作流。它是升版验收的一部分，不能代替完整插件、同步、界面和资源对照。[工作流](../.github/workflows/lite-upstream-behavior.yml) · [事件检查器](../build/lite/upstream_behavior.py)

试合并只读取已提交的快照，默认 `HEAD`，也可用 `--lite-ref` 指定。Git 将结果写成树对象，工作区、索引、分支及兼容基线均不变。若仓库是浅克隆，需先获取包含共同祖先的历史。`status: conflicts` 指示本次试合并有冲突，`status: clean` 表示可在隔离工作树复现候选合并。将报告的 `lite_commit` 和 `upstream_commit` 分别传给 `git worktree add --detach` 与 `git merge --no-commit --no-ff`，再用 `git write-tree` 核对候选树 ID。

`Lite native windows` 接受试合并报告中的 `upstream_commit` 和 `candidate_tree`，分别填入 `upstream_sha` 和 `merged_tree`。选择报告使用的 Lite 分支，并核对运行的 `lite_base`。GitHub runner 复算候选树，匹配后在临时工作树执行 AppKit 和 WebView2 测试，报告中记录实际的双亲提交与树 ID。两项留空时验证该工作流的检出提交。[原生工作流](../.github/workflows/lite-native-platform.yml)

试合并上游 `bad1d701` 的候选树已实际通过 macOS 的 5 项原生检查和 Windows 的 7 项检查，均无跳过。两份产物都记录同一 Lite 基础提交、上游提交和候选树。这个运行覆盖原生验证入口，提升版本前还需验证候选的 Linux、同步及资源回归。[实际试跑](checks/2026-12-03/upstream-native-trial-47027603264.json)

更新到 `9b65b6ad` 的试合并树为 `a2676b0c`。锁定版到新上游涉及 62 个契约文件和 47 个其他文件，合并无冲突，有三处已审查的 Lite 差异需要重新核对。现有正文传输、套接字和写半关闭三个补丁按原顺序应用成功，候选树已通过 macOS 和 Windows 的原生窗口工作流。上游新增按插件和账号控制重列的选项，以及本地插件目录不可读时的启动处理。Rust 的正式提供商管理需接入这些行为。[变更](checks/2026-12-03/upstream-changes-9b65b6ad.json) · [候选树](checks/2026-12-03/upstream-trial-9b65b6ad.json) · [补丁套用记录](checks/2026-12-03/upstream-transport-apply-9b65b6ad.json) · [候选原生运行](https://github.com/inscripoem/magpie-lite/actions/runs/47038096684)

试合并 `b6c843db` 得到树 `6f0aa4be`，覆盖 80 个契约文件和 56 个其他文件的上游变更，三项 Lite 差异待复核。上游在插件模型钩子加入显式刷新选项，并更新远程 Magpie 账号范围。同一试合并树上的 Go Linux 版本通过 10 轮加密 Library 迁移，覆盖旧版 v1 和两个方向的备份、WebDAV、S3、GitHub。三个传输补丁可依次套用。宿主源码摘要已变，需要按新契约复核。Library 迁移使用本地服务夹具。[变更](checks/2026-12-03/upstream-changes-b6c843db.json) · [试合并](checks/2026-12-03/upstream-trial-b6c843db.json) · [迁移](checks/2026-12-03/library-migration-47039544880.json) · [补丁套用记录](checks/2026-12-03/upstream-transport-apply-b6c843db.json)

试合并 `fae42d4` 得到树 `62b71fc`，三个插件传输补丁继续依次套用成功。这批上游改动还让同步能恢复提供商引用的已保存代理，并修复旧同步省略这些代理的情况。Linux 试合并候选通过 10 轮加密 Library CLI 对照和 25 项 Go 测试事件。三个新增代理用例实际覆盖含凭据、无凭据、旧状态修复和服务端未修改的路径。[试合并](checks/2026-12-03/upstream-trial-fae42d4.json) · [传输补丁](checks/2026-12-03/upstream-transport-apply-fae42d4.json) · [迁移及代理测试](checks/2026-12-03/library-migration-47044259957.json)

本机试合并 `d85a496253179dba639ebea091469b3cf5cc8987` 与 `e2e385c8fc3b7579e024654fcbbc7347b16fa113` 得到候选树 `2267ec91de76138fced97a15f9e0f867a5736cdd`。上游 9 个提交涉及 24 个运行时契约文件和 25 个其他文件。唯一两侧都改过的文件是插件文档，合并后仍保留插件宿主已审查的 `host.go` 修改。上游还改了账号与便携备份语义，升版前需用候选构建重新跑对应的插件和双向同步验证。本次记录仅覆盖 Git 合并及摘要检查。

试合并最新盘点的 `aacffe670` 得到树 `dcf7117c`。该候选已通过 10 个 Library 迁移和同步场景、macOS 与 Windows 的原生窗口检查，以及 11 项选定的上游新增行为测试；另有 19 项插件登录、认证和用量测试通过。三个传输补丁的上下文可套用，但旧的严格源码摘要不匹配；完整插件、页面、三平台及资源回归仍待验收，因此没有提升兼容锁。[变更与实测范围](checks/2026-12-03/upstream-aacffe670/README.md) · [认证与用量测试](checks/2026-12-03/upstream-auth-usage-47095716604/README.md)

该候选的传输试验还需重审原始及各中间阶段的两层源码锁。独立方案已固定补丁顺序、相关测试和 carrier 激活证据，并发现现有隔离测试环境会丢弃外层载体开关；尚未运行真实候选传输，也未放宽旧锁。[准备与验收缺口](checks/2026-12-03/upstream-transport-source-guard-aacffe670/README.md)

当前锁定 `18ce2cf158a380e46b0d6f941343f9bf4b4901fb`，保留六项审查过的源码差异。该版本的实际二进制通过新旧 v1 备份、同版 v2 部分备份和三个同步后端的交互。旧版只能读 v1，完整 v1 导出已通过回退检查。源码锁覆盖 2,921 个运行时、持久化与资源文件。[迁移实测](checks/2026-12-03/library-migration-47018137404.json)

移植在隔离分支中进行：记录当前锁定提交与候选提交，先审查候选的契约变化，再合入上游与必要的 Lite 改动。重新检查装饰资源变换的锚点、插件流控和持久化语义；更新 lock 时逐项审查每个允许差异及其 SHA-256，不能批量将新差异全部列为例外。之后重新构建两侧二进制并执行完整测试、平台检查、往返和同负载性能回归，完成后才宣称兼容候选版本。任何红项保留在报告中。

macOS/Windows 的原生行为必须在对应系统运行；交叉编译仅证明能编译。真实供应商及额外插件的检查需要隔离的测试账号与 fixture，当前工具不能替代它们。发布前还需落实 Lite 发行渠道、自更新来源、签名、完整产物及回滚流程；开发版本不代表已有独立发布渠道。
