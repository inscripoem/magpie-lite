# Loader 缓存与 URL 选择时机：待执行实验

此目录保存新的源码审查与拒绝差分。[双插件候选](../rust-multiple-installed/README.md)的 `3a09ef59…` binary、已测生成源和原始功能证据保持冻结。原样 Renew 拒绝差分已顺序运行实际 Go 与未改 3a09，得到两个真实 red；没有运行资源负载。下面的 URL 时序问题仍来自固定 B6 源码审查，尚未动态验证。修复源码在新的 `rejected-signin` 子目录，和本页引用的原始记录分开。

## 已确认的固定 B6 规则

`internal/plugin/providers.go:1606–1690` 的 `LoaderOptions` 以 `provider + NUL + account` 作 key。显式账号的 `from` 是对应 `json.RawMessage` 原始字节；空账号的 `from` 是该 provider 所有槽位按 key 排序后，以 key/NUL/raw/NUL 拼接的字符串。命中还要求宿主 generation 相同。`load` RPC 出错不更新 entry；成功时保存 RPC 前取得的指纹，不能改为 RPC 后的新 token 指纹。

新宿主启动使 generation 增加。`OnChange` 清 Go 的 options 表，但它在后台执行；`OnChangeNow` 先使 auth 文件重新可见。`auth.again` 表示刷新/保存已有账号，触发 `savedAgain→tellChanged`；新增或删除走另一条 relist 路径。外部改写相同账号不会必然发 `auth.again`：Bun `noteAuth` 只使该账号的 loader/info 失效，故不能仅依靠通知缓存。Go 另查原始凭据指纹。模型显式 refresh 与 `SetProviderOptions` 的模型/info 失效，不等于重建 `loaders`；不能顺手令所有模型刷新都清 loader 缓存。

Bun `options` 先 `fresh`，再读 auth、看 `loaders`。真实续期成功会 `forgetAccount`、写新凭据并发 `auth.again`/`signIn:renewed`；暂时失败或没有返回对象保留旧 token，并有退避；永久拒绝会发 `signIn:expired`。磁盘保存失败还保留花掉旧 refresh token 换得的新字段，下次重试保存，不能再次花掉旧 token。这些语义必须继续交给原始宿主，缓存只减少父进程的重复 `load` RPC。

Go 的 `pluginFetch` 先用缓存 options 的 baseURL 形成 URL，随后 Bun `fetchAs` 才 `fresh` 和重新取 loader，并继续使用传入的 URL。Rust `3a09` 每次先 `load`，可能先完成续期再形成 URL。若 loader 的 baseURL 随续期而变，首个请求可能走不同路由。目前原样 RenewCo 返回恒定环境 baseURL，已通过的双插件记录没有覆盖这条边界。

Go 还发现插件列表、安装 package/lockfile 或本地路径插件变动后，安排新宿主接收新请求，让旧宿主流完成；generation 失效必须与实际宿主身份相连。包内任意 JS 文件原地变化，并不等价于 B6 已承诺会检测的更新。当前 `3a09` 没有通用宿主重载，此项应先明确报缺口，不能用清缓存伪装完成插件热更新。

## 先让未改 3a09 出现真实 red

`expired_failure.py` 使用完全原样的 FakeCo/RenewCo、同一 `3a09` binary 和实际固定 B6 Go。先暖机并保存 Go 原始四行登录文件，再对两边同样原子替换 `renewco#2`：合成 refresh 改为 `r-gone-two`，expiry 设为过去，其他 token/账号不变。真实 Renew hook 会拒绝续期；环回厂商对它仍带来的旧 access 返回 401。

固定 Go 的 `OnSignIn→signInToldByHost→notePluginSaid→notePluginLapse` 实际保存了目标登录的失效状态；未改 `3a09` 忽略通知，原始登录文件完全未变。实际厂商401的错误消息也缺 Go 的提供商/HTTP/code 修饰。这两项均已独立核验为[真实 red](../../../../docs/checks/2026-12-03/rust-loader-cache-refusal/README.md)，不是启动、fixture guard 或连接错误。厂商收到哪个账号/URL/模型及完整错误都保留；两个实际 Bun 均已退出。

同一拒绝实验的8次暖机请求实际观察到 Go 4 次 load、3a09 8 次，但那只能证明控制调用行为不同，不能单独证明公开路由错误。

## 单独的 URL 切换探针

B6 原样 testdata 中没有按 token 改 baseURL 的 loader，且 `3a09` 对模块字节和唯一允许的 baseURL 有严格 guard。不能把修改后的插件直接喂给该 binary 后，将字节拒绝冒充 URL 时序 red。

后续拟新增 `prepare_url_probe.py`，准备明确标记的 Renew 派生模块及新控制源；目前该探针尚未编写、编译或运行。其主体将来自原样 `renew/index.js`，仅两处探针调整：`baseURL` 根据真实 `getAuth().access` 是否由真实 refresh 变成 `a-*`，选择同一 loopback origin 下的两个 API 路径；`keepAlive:false` 排除 Go 后台在公开请求前提前续期。真实 `auth.refresh`、fetch、写盘和 RPC 都保留。新控制源只更换嵌入模块及 fixture 的两路径白名单，运行时仍逐请求 load；其 binary 将有新摘要，不能叫作 `3a09` 本体。

建议先用自然到期运行。expiry 设在暖机窗口之后，进入 5 分钟刷新提前量前至少留 60 秒；暖机后检查剩余窗口，不足则直接记环境条件未满足并终止。到期后再发请求，使用明确的前后裕量，不根据单次好数重跑。一次旧 URL/新 access 的 Go 请求与一次新 URL/新 access 的控制请求，应由真实 loopback 账本判断。下一请求再验证 Go 是否切到新 URL。另可设计受控时钟预加载，但它会改变宿主时钟环境，必须单独标记、两边完全相同，不能混称自然到期；本次未实现这种替代。

## 后续缓存的最小边界

先限于单个实际 Bun host、两包四账号和当前 Chat 路径；不要缓存 token、fetch 函数或 JS 对象。父进程仅留必要的 baseURL/fetch 标志及调用前的原始账号 JSON 指纹，显式槽位需包含 provider，不能只按用户标签或 slot 后缀缓存。四账号的原始 auth 文件本身有 8 KiB 上限；如使用精确原始字节可避免短哈希碰撞和 JSON 重排导致的误判，但会多留一份小型合成凭据指纹，不应把整份解析文档永久挂进每条请求。

锁只保护 lookup/publish。RPC 不持有缓存锁；同账号冷 miss 的合并、取消和错误传播先按 Go 的实际行为测试，不能凭空保证只调用一次。记录发起时的实际 host generation、失效 epoch 和 auth 指纹，返回后检查宿主/失效 epoch 是否仍允许发布，保存的 from 仍是调用前指纹。refresh 导致 auth 变化时，下次必须 miss，不能把新 token 的 options 错配到旧 fingerprint。Go 的异步 OnChange 及重叠新旧宿主边界需要实际 oracle；过早或过晚清表都可能改变首条请求顺序，不能仅凭这个草案宣称完全等价。

以下规则必须得到独立 red/green，之后才测开销：

| 场景 | 要核对的真实结果 |
| --- | --- |
| 重复相同账号 / 不同 provider 同名标签 | Go 实际命中次数、URL、模型、凭证；namespace 不碰撞 |
| 外部同账号凭据原子替换 | 无 auth.again 时仍失效；同尺寸/同时间戳的近期写入不漏检 |
| 真实 OAuth 成功与下一请求 | 旧 fingerprint 不被错误缓存为新 token；一次刷新及正确持久化 |
| `r-down` / `r-none` / `r-gone` | 旧 token/退避/失效状态按 Go；不把 refresh 失败等同 load RPC 失败 |
| loader RPC 本身失败 | 不缓存失败，不吞错误；恢复后真实 loader 再次运行 |
| 写盘失败及重试 | 保留宿主 unsaved 行为，不再次花掉原 refresh token |
| 插件/安装锁文件外部变动 | 新宿主接新请求，旧流完成，旧 generation options 不进入新缓存 |
| account="" 与首账号变化 | 依整个 provider 原始 roster 失效，不固定到第一次选中的槽位 |

缓存大概率主要减少小控制 JSON、IPC、解析和调度开销；Bun 已经缓存真实 JS loader，外层缓存不会释放该 loader、模型目录或流缓冲。四个小 entry 会增加少量常驻内存，可能降低高并发瞬时分配，但这里没有数据支持节省数十 MiB，更不能把它当成达到 100 MB 的主路径。先记录实际消息字节、分配与 CPU，再决定是否值得保留。
