# 原样 RenewCo 拒绝路径的红绿修复

新 `4896d605…` binary 在原样 B6 FakeCo/RenewCo、同一个固定 Go 拒绝参考及原版四行登录输入下，已保存完全相同的目标 `lapsed` 状态，并返回完全相同的401错误消息及其他字段。原 `3a09` 的两项[真实 red](../rust-loader-cache-refusal/README.md)保持原样，未更改其 binary、源或记录。

| 运行 | 实际唯一 Bun PID | 结果 |
| --- | --- | --- |
| 固定 B6 Go 拒绝 oracle | 379714 | 保存原版lapsed与完整401修饰 |
| 未改3a09 | 379880 | 真实功能FAIL，未写lapsed且消息未修饰 |
| 新4896：同一拒绝案例 | 382535 | 全部最终登录字段与完整401精确匹配Go |
| 同一4896：完整双插件framed成功合同 | 382651 | 通过 |
| 同一4896：完整双插件socket成功合同 | 382710 | 通过 |

新的三个实际 Bun 全部退出。拒绝场景真实发出一次 `signIn:expired`，真实厂商收到正确旧凭据、模型和路径并返回一次401，auth文件保持拒绝后的原值。其余三个原版持久化账号逐字段不变，四个原版公开ID/pin均保留。完整成功合同在每种carrier中验证5模型目录的完整信封/顺序/created、4账号、13条完整厂商SSE、2个namespace前置拒绝、真实load与OAuth刷新/写盘。

新覆盖层只补请求内通知/状态顺序与该形状的JSON错误处理，不加缓存或改插件源码。`lapsed` 增删和 `error.message` 替换通过原始字节跨度完成；未知字段、原ID与未来数字没有通过重新序列化丢失。[源码、复现及具体限制](../../../../build/lite/experiments/rust-loader-cache/rejected-signin/README.md)

首次 source-v1 的9项单测中有1项真实失败：错误JSON对象起始后的空白没跳过。完整编译/失败单测日志及当时源摘要保留；该版没有启动runtime。source-v2 修正一行后9项全通过。另有一次driver参数缩写工具错误，未启动runtime，单独记在工具错误记录。新4896的三个实际功能运行首次均通过，没有挑选资源结果。

[构建与工具来源](build.json) · [实际编译的24源输入](compiled-sources.json) · [独立核验](verified.json) · [进程退出](cleanup.json) · [完整摘要](SHA256SUMS)

没有资源采样或30并发，也没有测macOS/Windows/界面。后台独立通知调度、通用401模型分类、插件建议/too-long等错误改写、其他协议、热更新与完整迁移仍未完成；本次green只对应已列原始案例。下一步的同binary资源测试必须独立记录，不能套用旧候选内存数字。
