# Lite 的减弱动态效果视觉基线

这次验证使用上游 `18ce2cf158a380e46b0d6f941343f9bf4b4901fb` 的原始前端，对照 Lite 打包资产。未修改 `internal/gui/assets`。源文件摘要、工具版本与包体变化见 [provenance.json](provenance.json)。

会话索引保留原版的双栏布局、静态点阵与窄屏底图。打包时仅让 `sessIndexHero` 进入原版的 `reduced` 绘图分支，继续在进度更新时重绘，停止独立逐帧绘图。保留此前的同步导航切换与静态未知进度条，也保留 spinner、已知进度条宽度过渡和其他控件动效。没有改写用户的减弱动态效果设置或同步内容。

打包器现在只匹配需要变换的源码锚点，原版绘图实现整体保留。上游仅调整点阵间距等绘图细节时会自动沿用，改变减弱动态效果入口时仍拒绝打包并要求审阅。

## 已完成的验证

- [Go red-before](go-red.log) 真实失败于 Lite 丢失原布局、静态插画及绘图实现。[Go green-after](go-green.log) 为整个 `build/assetpack` 包通过。
- [浏览器 red-before](browser-red.log) 真实失败于 canvas 数量 `0 !== 1` 与静态插画为 `null`。
- [最终 Chromium 运行](chromium-green.log) 为 23 项通过，0 失败。覆盖 en、zh、zh-TW、ja、de，以及 1100 px 和 420 px。
- [三平台 CI 核验](ci-verification.json)对应提交 `438f283bceb4`，Linux、macOS、Windows 的 Chromium 与 WebKit 六组均为 23 项通过、0 失败。三个产物已核对摘要与 ZIP CRC，24 张原版与 Lite 截图已打开检查。[完成的工作流](https://github.com/inscripoem/magpie-lite/actions/runs/47068672558)
- 像素对照使用原版的系统减弱动态效果模式与 Lite 的系统无偏好模式。固定同一绘图随机种子与 33% 进度，比较 canvas 完整像素及文字、底图的几何尺寸。然后阻塞下一次进度回复，在 8 个浏览器动画帧内观察 canvas 绘制次数保持不变。等待下一轮轮询和观察帧均受 10 秒超时约束，清理时释放所有阻塞回复并关闭 context。
- 键盘切换侧栏、进度从未知到 33% 再到 100%、系统动态效果偏好切换、遮盖原始值按需展开与详情页操作均通过。
- [源码兼容保护](source-compat.log) 通过，2921 个受保护文件、6 项原有审阅优化。兼容锁无需变更。修改的 Go 文件通过 gofmt。

宽屏英文截图 [原版减弱动态效果](chromium-en-1100-upstream-reduced.png) · [Lite](chromium-en-1100-lite.png)。窄屏中文截图 [原版减弱动态效果](chromium-zh-420-upstream-reduced.png) · [Lite](chromium-zh-420-lite.png)。已实际打开检查四张页面截图。精确像素断言针对静态点阵，整页的 spinner 与 skeleton 动画相位可不同。

恢复静态插画后，Lite 资产 zip 从 3,572,521 bytes 变为 3,574,131 bytes，增加 1,610 bytes。这不是内存基准记录，未据此推算整棵应用的内存变化。

后续采用标准 ZIP 的最高 Deflate 级别，409 项资源的解包字节保持一致，资产 zip 为 3,546,863 bytes。实际打包 CPU 中位增加约 347 ms，构建时复用局部压缩器。[压缩阶段的独立核验](../../../../build/lite/experiments/package-resources/README.md)

压缩版提交 `6edf1889b1eb` 也已完成[三平台工作流](https://github.com/inscripoem/magpie-lite/actions/runs/47072189328)，六组浏览器同样报告 138 项通过、0 失败。三平台的双向加密备份与本地 S3、Linux 的 GitHub 与 WebDAV 均通过。新产物截图的名称、尺寸和摘要已核对；本轮未重复人工打开。[压缩版独立记录](ci-compressed-47072189328.json)

## 验证边界

本机没有 WebKit revision 2336 缓存，官方 CDN 下载被当前环境网络策略以 `403 Domain forbidden` 拒绝。保持现有网络配置后，同一提交已在三平台 CI 完成 Chromium 与 WebKit 验证。这些 headless 浏览器证据覆盖打包页面，真实平台 WebView 内存与全量上游套件仍分别验收。

## 复现入口

以 `go run ./build/assetpack internal/gui/assets /tmp/lite-assets.zip --lite` 生成资产并解压后，把 `LITE_ASSETS` 指向解压的 `assets/`，运行 `node --test build/lite/package-browser.test.cjs`。默认检查五种语言及两个宽度。`BROWSER=webkit` 选择 WebKit，`CHROMIUM_EXECUTABLE_PATH` 可以指定已安装的 Chromium，`LITE_VISUAL_ARTIFACTS` 可以保存上述两组截图。Go 命令使用隔离的 HOME，并把 GOPATH、GOMODCACHE、GOCACHE 固定到更换 HOME 前的缓存位置。
