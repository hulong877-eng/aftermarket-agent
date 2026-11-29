# SSE 经 Nginx 的缓冲行为（实验记录）

日期：2026-11-28
目的：验证 `proxy_buffering off` 是否真的影响流式体验，并确定 Nginx 配置。

## 方法

- 上游：`python:3.11-slim` 跑一个 stdlib HTTP 服务，每 0.3s 发一个 SSE 事件，共 10 个 + done
- 代理：`nginx:1.27`，同一条 network，两条 location：
  - `/buffered/`：`proxy_buffering on`（默认）
  - `/stream/`：`proxy_buffering off; proxy_cache off; proxy_read_timeout 3600s;`
- 客户端：Windows 侧 `httpx.stream`，记录每个数据块的到达时刻
- 复现：`experiments/sse/`（app.py、nginx.conf、measure.py）

## 结果

| 配置 | 块数 | 首块到达 | 总时长 | 到达时间点 |
|---|---|---|---|---|
| 缓冲（默认） | 1 | 3.21s | 3.21s | 1 |
| 关缓冲 | 11 | 0.04s | 3.04s | 11（间隔 0.3s） |

## 结论

1. **必须关闭 `proxy_buffering`**。否则用户先看到 3 秒空白，然后所有 token 一次性出现——看起来像"卡住"，这是 SSE 最常见的线上问题。
2. 必须同时设置 `proxy_cache off` 与 `proxy_read_timeout 3600s`（默认 60s 会断长连接）。
3. 上游若使用 keep-alive 且无 Content-Length，缓冲模式下可能一直等到超时；真实服务应显式 flush，并在结束时关闭或分块。
4. `http2` 对 SSE 的影响本次未测（Nginx 开 h2 时的缓冲行为与客户端实现有关），M1 用真实配置再验证一次；如异常，SSE 走独立 server 块并关闭 h2。

## 应用到生产配置

```nginx
location /v1/chat/stream/ {
    proxy_pass http://gateway;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    chunked_transfer_encoding on;
}
```
