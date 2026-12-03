# 原样 RenewCo 续期拒绝的真实 red

固定 B6 Go 与未改 `3a09ef59…` 在完全原样 FakeCo/RenewCo、相同四行原版登录输入和实际 Bun 1.4.2 下，各完成 8 次暖机请求，然后由同样的合成凭据原子替换触发真实续期拒绝。两边的 Renew hook 都对 `r-gone-two` 抛出 `signIn:expired`，环回厂商都对正确的旧 access、模型和 endpoint 返回一次 401。

Go 实际写入 `lapsed="two@renew's RenewCo sign-in has expired — sign in again"`；3a09 的原始 `logins.json` 完全没变，目标差分以真正的 `FAIL` 和退出码 1 结束，没有使用插件字节拒绝或工具错误代替行为 red。

同一次请求还有第二项差异：Go 错误消息为 `RenewCo: synthetic expired OAuth credential (HTTP 401, invalid_api_key)`；3a09 为未经修饰的 `synthetic expired OAuth credential`。两边的 HTTP 状态、其他 error 字段和公开四个账号 ID/pin 相同，其余三个持久化账号没有变化。新修复必须同时比较状态和错误正文，不能只修改测试预期。

| 运行 | 结果 | 实际唯一 Bun PID | 暖机 load RPC | 目标登录状态 |
| --- | --- | --- | --- | --- |
| 固定 B6 Go | 通过 oracle | 379714 | 4 | 保存原版 lapsed |
| 未改 3a09 | 真实功能 FAIL，exit 1 | 379880 | 8 | 未保存 lapsed |

两个实际 Bun 均已退出。每边只调用一次真实拒绝 hook，auth 文件保持原子替换后的原值，没有伪造刷新应答、token 或 RPC。没有网络供应商、资源采样、30 并发或派生 URL 探针；所有模型凭据均为新的临时 HOME 中的合成值。[新的实验准备与源码规则](../../../../build/lite/experiments/rust-loader-cache/README.md)

原始 [Go 记录](go/result.json)、[3a09 red](3a09/result.json)、实际 Bun 逐条 RPC、auth 与 logins 文件均单独保留。[独立核验](verified-red.json)不复用合同工具的断言，重新核对实际 PID、原始登录字节、原版 pins、真实 hook、vendor 401、持久化差异及错误正文差异。工具首次运行即得到该 red，没有失败重试或挑选数据。

此处先封存已确认的两项缺口。任何修复都使用新的独立覆盖层与新 binary；`3a09`、其成功场景记录和这里的原始文件不改写。B6 的 baseURL 切换时机仍只有源码推断，没有在本实验执行，不能把这个永久拒绝 red 当成动态 URL red。
