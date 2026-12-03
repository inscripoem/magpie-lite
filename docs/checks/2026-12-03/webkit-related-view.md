# GTK3 双窗口共享渲染进程实验

在 WebKitGTK 2.50.6 与私有 Xvfb/D-Bus 会话中，共享两个合成窗口的渲染进程减少了约 30–33 MiB PSS，但面板渲染进程终止时，主窗口也会失效。因此保留默认的独立渲染进程。实际运行使用两个最小本地文档，没有 Magpie 网关、账户或 Bun 负载。数据不能外推为 Magpie 的实际内存降幅。[原始采样](webkit-related-view.json)

| 首先创建的窗口 | 独立时进程树 PSS | 共享时进程树 PSS | 减少 |
| --- | ---: | ---: | ---: |
| 面板 | 241.26 MiB | 210.85 MiB | 30.41 MiB |
| 主窗口 | 243.99 MiB | 211.08 MiB | 32.91 MiB |

每组在两个合成文档都发出就绪消息后，每 100 ms 采样一次，共十次。表中为进程树 PSS 的中位数。两种窗口创建顺序下，独立组有两个内容进程，共享组有一个。销毁并重新创建第一个窗口后仍是这一结果。另开一个独立 URI scheme 的合成远程窗口，两组都新增一个内容进程。

四次运行均退出 0。每页通过自己的管理器收到消息，两个窗口隐藏重开时保留各自的输入，首先创建的窗口销毁后正常释放，存活窗口保留原输入。最后通过 WebKit 自带 API 终止面板渲染进程。独立组中主窗口仍返回预期文档状态，共享组中主窗口与面板都收到终止事件。两组的第三个独立渲染进程均未终止。这里验证的是 WebKit 原型，未验证真实 Magpie 插件、登录页或 Wayland 行为。[C 夹具](../../../build/lite/experiments/webkit-related-view/related_probe.c) · [采样程序](../../../build/lite/experiments/webkit-related-view/run_probe.py)

WebKit 的 `webkit_web_view_new_with_related_view` 同时复用原视图的内容管理器、设置和页面策略，不能直用于 Wails 按内容管理器区分窗口的调用路径。夹具使用 `g_object_new` 分别指定 `related-view`、独立的 `user-content-manager` 和独立的 `settings`。WebKit 对关联页面使用弱引用，网络和 GPU 偏好匹配时可复用内容进程。独立管理器和页面状态仍不能隔离渲染进程退出。[构造函数](https://github.com/WebKit/WebKit/blob/webkitgtk-2.50.6/Source/WebKit/UIProcess/API/gtk/WebKitWebViewGtk.cpp#L372-L403) · [页面配置](https://github.com/WebKit/WebKit/blob/webkitgtk-2.50.6/Source/WebKit/UIProcess/API/glib/WebKitWebView.cpp#L823-L831) · [进程选择](https://github.com/WebKit/WebKit/blob/webkitgtk-2.50.6/Source/WebKit/UIProcess/WebProcessPool.cpp#L1309-L1326)

从仓库根目录运行。采用已有的 [GTK3 夹具镜像配置](../../../build/lite/native.Dockerfile)，挂载单独的输出目录，一次运行一个夹具。WebKit sandbox 保持启用。

```sh
docker build -t magpie-lite-webkit-probe - < build/lite/native.Dockerfile
out=$(mktemp -d)
docker run --rm --network none --user "$(id -u):$(id -g)" \
  --mount type=bind,source="$PWD",target=/workspace/magpie-lite,readonly \
  --mount type=bind,source="$out",target=/results \
  --env PYTHONPATH=/workspace/magpie-lite/build/lite \
  --workdir /workspace/magpie-lite/build/lite/experiments/webkit-related-view \
  magpie-lite-webkit-probe sh -eu -c '
    ulimit -c 0
    cc -std=c11 -Wall -Wextra -Werror=implicit-function-declaration \
      related_probe.c -o /results/related_probe $(pkg-config --cflags --libs gtk+-3.0 webkit2gtk-4.1)
    dbus-run-session -- xvfb-run -a python3 run_probe.py /results/related_probe /results/runs
  '
```

保留独立渲染进程的后续方向是复用已有 `panel-opened` 预热逻辑，让直接打开主窗口的 Linux 启动无需立即创建未使用的面板。另一处可测量的重复工作是多语言资源。当前核心与六个内置插件共约 4.4 MB 字典源码，每个窗口都会初始化所有四套翻译。可验证打包时将字典转成惰性工厂，仅创建访问过的语言对象，保留同步翻译、语言即时切换和插件词条优先级。源码体积不等于可节省的内存，这一方向尚未测量。[面板生命周期](../../../internal/gui/lightweight.go) · [核心字典](../../../internal/gui/assets/i18n.js) · [插件词条注册](../../../internal/gui/assets/kernel.js)
