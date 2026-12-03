# 网关入口开支试验

Linux amd64 上使用两个真实 Bun 插件、四个合成账号和相同的 Lite 资源包。每个进程先校验两个模型和两条预热响应。30 个客户端各读取约 4 MiB SSE，每 16 KiB 暂停 5 ms，并验证正文摘要和结束事件。

`stock` 使用正常的 `serve`。`listener` 直接启动 Magpie 的网关监听器，保留它的刷新、接管和关停工作。`handler` 在夹具的 HTTP 监听器内使用原 `gateway.New().Front()`，保留真实网关路由、请求鉴权与用量处理。两种精简入口仅接受隔离的夹具配置。完整发行版还需覆盖 CLI 启动、后台同步、外部配置重载、TLS 与 LAN、窗口及托盘等职责。[实测结果](../../../../docs/benchmarks/2026-12-03-linux/plugin-body-transport/README.md#网关入口与驻留页)

在仓库根目录，用 Go 1.26.8、Bun 1.4.2 生成与实测相同的迭代器通路和三种入口。三个可执行文件都放在 tmpfs，保持映射页的类型一致。

```sh
work=$(mktemp -d /dev/shm/lite-gateway.XXXXXX)
exp="$PWD/build/lite/experiments/gateway-entrypoint"
body="$PWD/build/lite/experiments/plugin-body-transport"
python3 "$body/prepare.py" "$PWD" "$work/body"
python3 "$exp/prepare.py" "$PWD" "$work/maps" --body-overlay "$work/body/overlay.json"
make -f Makefile.lite lite-assets
bash "$exp/build.sh" "$PWD" "$(command -v go)" "$work/maps" "$work/bin"
python3 "$exp/compare.py" --repo "$PWD" --bun "$(command -v bun)" \
  --stock "$work/bin/stock" --listener "$work/bin/listener" --handler "$work/bin/handler" \
  --body-overlay-mode iterator --out "$work/results"
```

三轮轮换顺序。`pss_bytes_by_role_at_total_pss_peak` 记录整树峰值时各进程的贡献。独立角色峰值可以出现在不同采样时刻。每轮要求传输日志记录两次预热和 30 次负载上传全部完成。
