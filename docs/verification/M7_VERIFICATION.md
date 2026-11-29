# M7 验收记录：OTel 追踪 / TLS / 收口

日期：2026-11-29

## 一、OTel 追踪

| 项 | 结果 |
|---|---|
| 埋点方式 | FastAPI 入站 + httpx 出站，OTLP gRPC → Jaeger |
| Jaeger 可见服务 | `chat`、`agent`、`knowledge`、`gateway` |
| 样例 trace | `chat POST /v1/chat/messages`：**14 spans、2 services、depth 4、3.11s** |
| 关键 span | `chat POST` 2.91s → `agent POST /v1/agent/run` 2.9s → 3 次模型调用（152ms / 147ms / 232ms） |

![Jaeger trace](../screenshots/jaeger-trace.png)

新增指标：`agent_turn_seconds{intent}`（轮次耗时直方图，含模型调用），
补上 M6 里“P95 被健康检查拉低”的测量口径问题。

## 二、TLS

| 项 | 结果 |
|---|---|
| 证书 | 自签 RSA2048，CN=localhost，365 天（`deploy/nginx/certs/`，已 gitignore） |
| 端口 | 80 → 8080，443 → 8443 |
| 验证 | `curl -k https://127.0.0.1:8443/healthz` → `{"status":"ok","service":"gateway"}` |
| HTTP 仍可用 | http://127.0.0.1:8080/ 正常 |

## 三、构建与磁盘问题（本轮真实故障）

| 现象 | 原因 | 处理 |
|---|---|---|
| 镜像构建 `No space left on device` | E 盘 8GB ext4 数据镜像写满（73 个镜像 + 4.6GB 构建缓存） | `builder prune` + `image prune` 释放 3.2GB；`truncate` 扩容到 **16GB** 并 `resize2fs` |
| 每次改 requirements 都重下 torch | torch 层在 `COPY requirements.txt` 之后 | Dockerfile 调整：torch 先装，且不依赖 requirements.txt，独立缓存 |

扩容后：`/var/lib/docker` 16GB，已用 4.2GB，可用 11GB。

## 四、收口产出

- `docs/DEMO_SCRIPT.md`：10 分钟演示脚本（9 个环节，含预期输出与话术）
- `docs/RESUME_BULLETS.md`：4 条主 bullet + 3 条备选 + 主动说明的边界
- `README.md`：状态、访问入口、命令、已知简化
- 打包：`aftermarket-agent.zip`（排除 `.env`、证书私钥、缓存）

## 五、仍然存在的缺口（如实列出）

| 缺口 | 说明 |
|---|---|
| gRPC 链路未追踪 | agent → knowledge 的 gRPC 调用没有 span，Jaeger 里只有 HTTP 两跳 |
| 告警规则 | Grafana 只有面板，没有 alert rule |
| SSE 仍是回放 | 模型 token 级流式未接（当前完整生成后分块推送） |
| 附件上传 | 设计里的图片凭证未实现 |
| 镜像/数据库物理拆分 | 单镜像多入口、单 Postgres 逻辑隔离（已在 README 标注） |
| 真实模型并发 | 压测用回放，模型侧并发上限未测 |
