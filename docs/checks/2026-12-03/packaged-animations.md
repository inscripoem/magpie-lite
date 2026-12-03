# 打包界面的侧栏与索引动画

Lite `f1b49ef2b` 在打包时让侧栏切换沿用上游的即时布局路径。会话索引页去掉装饰画布和扫光，保留进度文字、指示器和进度条。索引读完后，进度显示 100%，直到会话列表接替。三个输入文件的内容均与固定上游 `f2bc0542` 一致，打包器对改写处检查匹配内容，并对移除的画布代码校验摘要。[提交](https://github.com/inscripoem/magpie-lite/commit/f1b49ef2bcd13695cb9f3c52237bbcf022d0d60f)

在 Debian 13 上以 Chromium 156.0.8078.79 对照两个已解包的 Lite 资源。视口为 1100 × 900 CSS 像素，DPR 为 2，两边都允许动画，并在夹具里关闭加载鸟以测量索引页的重绘。测试用 Enter 切换侧栏，随后让索引停在 33%，分别采样约 2.4 秒。CPU 来自 CDP `threadTicks`，覆盖该页的渲染主线程。这是索引页的一组样本。[原始测量](packaged-animations-pilot.json)

| 指标 | 原包 | 候选包 |
| --- | ---: | ---: |
| 侧栏切换调用 View Transition | 1 | 0 |
| 索引画布重绘 | 145 | 0 |
| 渲染主线程 CPU 时间 | 555.0 ms | 236.5 ms |
| 脚本 CPU 时间 | 68.6 ms | 10.9 ms |
| 布局次数 | 185 | 42 |
| 资源 ZIP | 3,566,001 B | 3,564,112 B |

同一项打包回归在原包找到了一个画布，退出码为 1。候选包通过了键盘激活、布局保存、ARIA 状态、33% 和 100% 进度、减少动态效果及加载完成检查，退出码为 0。三项打包器测试通过。候选包使用的四个检验及打包文件经逐字节核对，与正式合入的版本一致。[本地回归记录](packaged-animations-local-tests.json)

合入提交 `f1b49ef2b` 的 Ubuntu job 通过资源包检查。Chromium、WebKit 各通过 12 项，零失败、零跳过。转入新版上游的三平台工作流后，旧矩阵停止。旧 Windows job 已通过资源包检查，随后中止浏览器安装，旧 macOS job 在启动前取消。[合入运行记录](packaged-animations-47018601169.json) · [Ubuntu 浏览器日志](https://github.com/inscripoem/magpie-lite/actions/runs/47018601169/job/143954320747#step:15:1)

升级后的 Lite `eed6e9a5f` 跟进了上游 `18ce2cf1`，沿用同一打包优化和回归测试。Ubuntu、Windows 和 macOS 均完成原生打包及完整兼容流程。三个平台各自的 Chromium 和 WebKit 均通过 12 项，零失败、零跳过。[新版运行记录](packaged-animations-47018851282.json) · [新版三平台 CI](https://github.com/inscripoem/magpie-lite/actions/runs/47018851282)

## 复现

用同一 Go 版本在 `c58e84cd9` 和 `f1b49ef2b` 分别执行 `go run ./build/assetpack internal/gui/assets assets.zip --lite`。解包后将两个 `assets/` 目录的绝对路径传给测量脚本。脚本采用仓库的 Playwright 依赖，可通过 `CHROMIUM_EXECUTABLE_PATH` 指定 Chromium。归档的首轮采样来自本地试验脚本，复现版本参数化了路径，并在采样前等待切换到预期的布局。[测量脚本](../../../build/lite/experiments/packaged-animations/measure.cjs)

```sh
node build/lite/experiments/packaged-animations/measure.cjs /path/to/baseline/assets /path/to/candidate/assets
LITE_ASSETS=/path/to/candidate/assets node --test --test-name-pattern 'sidebar and session index' build/lite/package-browser.test.cjs
```

锁定 `18ce2cf1` 的同一份资源用普通与 Lite 配方打包，ZIP 为 6,899,575 → 3,572,521 字节，减少 48.22%。Lite 移除了演示视频、图像和部分装饰动画。[当前上游下的打包页面验证](packaged-animations-47018851282.json)
