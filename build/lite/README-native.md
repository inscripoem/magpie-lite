# Linux 原生窗口检查

`native_check.py` 运行真实的 GTK/WebKit 程序，自己创建私有 Xvfb 和 D-Bus 会话，使用临时 HOME、合成设置和本地托盘 watcher。它通过真实托盘 `Activate` 接口、窗口管理器的 Alt+F4、Escape、键盘输入及实际 WebKit 无障碍树检查内容与状态。源码树不需要修改；首次创建窗口补丁也不会自动启用。

每个结果目录必须为空，失败时写 `passed: false`，保留错误和截图；不能复用旧的通过结果。读取 X 显示失败不会被计作“窗口已关闭”。程序及其已识别的子进程会被回收；截图和 JSON 是开发诊断，不进入发布包。

控件角色按 AT-SPI 枚举识别，避免依赖不同库版本的角色名称。失败时另存 `failure-state.json`（X 窗口树与可见无障碍节点），CI 同时输出诊断日志；归档下载不可用时也能定位失败。日志来自隔离的合成配置。

## 构建并运行夹具

先按 [构建文档](../../docs/lite-development.md)生成 Linux 原生程序，准备上游指定版本的 Bun。测试镜像提供 GTK/WebKit 开发及运行库，便于在同一环境构建和运行。它不包含 Go、Bun 或应用产物。

```sh
# 此 Dockerfile 不需要源文件作为构建上下文。
docker build -t magpie-lite-native-check - < build/lite/native.Dockerfile
mkdir -p dist/checks/native

# 从仓库根运行。Bun 指向实际 Linux 可执行文件。
docker run --rm --network none --user 1000:1000 \
  --mount type=bind,source="$PWD",target=/workspace/magpie-lite,readonly \
  --mount type=bind,source="$PWD/dist/checks/native",target=/results \
  --mount type=bind,source=/absolute/path/to/bun,target=/opt/bun,readonly \
  magpie-lite-native-check \
  python3 build/lite/native_check.py dist/magpie-linux-amd64 \
    --bun /opt/bun --out /results/current-en \
    --lang en --hidden-seconds 65 --exercise-lightweight
```

镜像内默认 UID 为 1000，需要能读取源码/二进制和写入结果目录；其他非 root UID 可以用 `--build-arg FIXTURE_UID=...` 构建并选用相同运行 UID。保留 WebKit sandbox。Linux 原生程序链接的 libc/GTK/WebKit 必须能在测试镜像中运行；可在镜像中绑定 Go 与缓存按原生配方构建，不能将较新发行版编译的程序在旧运行库上加载失败记作功能不兼容。

已安装依赖的 Linux 开发机也可直接运行 `/usr/bin/python3 build/lite/native_check.py ...`；系统 Python 需要有 `pyatspi` 与 `dbus`。脚本会创建自己的显示和总线，不操作正在使用的桌面。容器运行时的 `--network none` 为完整网络隔离，测试期间只需要 loopback。

## 覆盖与限制

- 基础流程：托盘启动，首次打开面板，Escape 和窗口管理器关闭后重开，第二次启动打开 Providers，真实自定义供应商表单的未保存名称输入，隐藏和不带新 URL 的重新打开。
- `--hidden-seconds 65`：轻量模式明确关闭时，将草稿隐藏超过两个 30 秒检查周期，再核对窗口 ID 和输入值保留。默认值 0 只检查立即重开，不能声称长时保留已经验证。
- `--exercise-lightweight`：用实际编辑器的 Cancel/Discard 确认丢弃合成草稿，再通过真实 CLI 显式开启原有 `lightweight` 设置，等待实际窗口销毁，检查网关仍能响应，然后检查面板和主窗口重新创建及显示内容。没有缩短产品计时器或强制改变默认设置。
- `--expect-main-on-first-open` 验证 Linux 仅用托盘面板时只有一个 WebKit 内容进程，随后照常检查主窗口创建。GTK 可以在隐藏窗口取得 XID 前加载页面，因此按内容进程判定。Linux CI 对 Lite 原生构建启用此项。
- `--lang` 支持 en、zh、zh-TW、ja、de；不同语言和原版/候选应顺序执行，每次使用新输出目录。一次只运行一份 GUI 检查，正确性检查与资源基准分开。

`times` 记录从触发操作到无障碍内容可见的时间，包含 CLI/托盘调用、页面加载、无障碍查询与进程跟踪开销；它不是纯首帧测量。进程快照用来确认生命周期，不作为未经插桩的资源对照。

窗口检查使用空的合成配置。并发 Bun 负载另行测量。Wayland、真实托盘点击、快速重复操作及其他平台各有独立验收范围。

## 同负载资源对照

在前面的隔离测试容器内绑定两侧原生二进制、Bun 和可写结果目录。使用上游固定提交生成原版，再用相同 Go 版本、原生 tags 和链接参数生成 Lite。以下在容器仓库目录启动私有显示与托盘 watcher，比较仅托盘状态。分别传入容器内的原版、Lite、Bun、结果文件路径。

```sh
dbus-run-session -- xvfb-run -a -s '-screen 0 1280x1024x24' bash -ec '
  openbox --sm-disable > /tmp/lite-bench-wm.log 2>&1 &
  wm=$!
  python3 build/lite/native_fixture.py > /tmp/lite-bench-tray.log 2>&1 &
  tray=$!
  trap '\''kill "$wm" "$tray" 2>/dev/null || true; wait "$wm" "$tray" 2>/dev/null || true'\'' EXIT
  gdbus wait --session --timeout 10 org.kde.StatusNotifierWatcher
  python3 build/lite/benchmark.py "$1" "$2" --bun "$3" --out "$4" \
    --native-tray --mixed-plugins --concurrency 5 30 --trials 3 --settle-seconds 10
' bash /original/magpie /lite/magpie /opt/bun /results/original-vs-lite.json
```

两个 fixture 提供商的请求分开计数，流的内容 hash、事件数量与结束均校验。采样包含网关、Bun、WebKit 子进程，显示服务器、窗口管理器和 watcher 作为外部夹具。此命令测量未打开窗口的托盘模式，已打开窗口的内存和实际交互耗时需要另测。
