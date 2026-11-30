> **已废弃**：本文描述的是 2026-11 微服务版本的服务间通信。
> 当前架构为单进程模块化单体，模块间为进程内函数调用，
> 见 ADR-0006。保留此文仅作设计演进记录。

# P1 通信技术选型（Communication Matrix）

> 一句话：**对外 REST + SSE，对内 HTTP/JSON，只有 agent→knowledge 用 gRPC。**
> 每条链路都必须有：协议、超时、重试策略、幂等语义。

---

## 1. 全链路选型表

| # | 链路 | 协议 / 编码 | 同步性 | 超时 | 重试 | 幂等 | 为什么 |
|---|---|---|---|---|---|---|---|
| 1 | 浏览器 → Nginx | HTTPS（TLS1.2/1.3）+ HTTP/1.1 | 同步；流式用 SSE | 普通 30s；SSE 3600s | 客户端行为 | — | 浏览器只认 HTTP；SSE 单向流足够 |
| 2 | Nginx → gateway | HTTP/1.1 + keep-alive，JSON | 同步 | 30s（SSE 透传） | 不重试 | GET 幂等 | 同机低延迟，JSON 可读 |
| 3 | gateway → chat | HTTP/1.1，JSON | 同步 | 连接 1s / 读 5s | 不重试 | GET 幂等 | 简单、可 curl 调试 |
| 4 | chat → agent | HTTP/1.1 + **SSE** | 同步流式 | 90s（模型长尾） | **不重试** | `request_id` 去重 | 重试会产生重复工具调用 |
| 5 | **agent → knowledge** | **gRPC / HTTP2 + protobuf** | 同步 | **deadline 3s**（Ingest 30s） | 1 次（仅 `UNAVAILABLE`） | 只读，天然幂等 | 高频、强类型、deadline 可传 |
| 6 | agent → order | HTTP/1.1，JSON | 同步 | 2s | GET 可重试 1 次 | GET 幂等 | 低频、CRUD 型；gRPC 收益小 |
| 7 | agent → ticket | HTTP/1.1，JSON | 同步 | 3s | **不重试** | `Idempotency-Key` | 写操作，重试会重复建单 |
| 8 | ticket → Redis Stream | RESP（redis-py） | 异步 | 发布 500ms | outbox 补投 | `event_id` 去重 | 削峰 + 至少一次 |
| 9 | worker → order（退款） | HTTP/1.1，JSON | 同步 | 5s | 3 次，指数退避 | `refund idem_key` | 支付可能超时，必须可重试 |
| 10 | worker → ticket（回写） | HTTP/1.1，JSON | 同步 | 3s | 3 次 | 按 `event_id` 幂等 | 回写可安全重试 |
| 11 | 服务 → Postgres | PostgreSQL 协议（asyncpg/psycopg 连接池） | 同步 | `statement_timeout=2s` | 不自动重试事务 | 事务语义 | 事务失败要应用层决策 |
| 12 | 服务 → Redis（缓存/限流） | RESP | 同步 | 300ms | 缓存不重试 | — | 缓存失败应降级，不阻塞主流程 |
| 13 | knowledge → Chroma | HTTP（Chroma server） | 同步 | 2s | 1 次 | 只读 | 独立容器，便于扩容 |
| 14 | 全部 → OTel Collector | OTLP over **gRPC（4317）** | 异步批量 | 1s | best-effort | — | 标准协议；失败不影响业务 |
| 15 | Prometheus → 各服务 | HTTP pull `/metrics` | 拉取 | 5s | — | — | 标准做法 |

---

## 2. 为什么只有 agent→knowledge 用 gRPC

| 判断维度 | agent→knowledge | agent→order/ticket |
|---|---|---|
| 调用频次 | 每轮对话 1—3 次，最高 | 每次会话 0—2 次 |
| 数据结构 | 固定：query/top_k → chunks | 多变：订单、工单、审批 |
| 延迟敏感 | 高（直接影响首 token） | 中 |
| 调试成本 | 可接受（有冒烟测试） | 高（写操作要看得见） |
| 契约稳定性 | 高（检索字段稳定） | 中（业务会变） |

**结论**：gRPC 的收益（强类型、HTTP/2、deadline、metadata）在检索链路上最大，在写操作链路上被调试成本抵消。

**什么时候改**：如果 `agent→ticket` 的 QPS 超过 500 或需要双向流，再抽成 gRPC；否则不动。

---

## 3. 为什么 SSE 而不是 WebSocket

| 维度 | SSE | WebSocket |
|---|---|---|
| 方向 | 服务端 → 客户端单向 | 双向 |
| 浏览器支持 | 原生 EventSource | 需 JS |
| 断线续传 | 原生 `Last-Event-ID` | 自己实现 |
| 代理/网关 | HTTP 友好 | 需要 upgrade 配置 |
| 适用 | 打字机输出、进度推送 | 语音、协同编辑 |

售后聊天只需要“服务端持续吐 token”，SSE 足够；WebSocket 会引入心跳、重连、帧管理等额外工作。

---

## 4. 为什么 Redis Streams 而不是 Kafka / RabbitMQ

| 维度 | Redis Streams | RabbitMQ | Kafka |
|---|---|---|---|
| 组件数 | 已有 Redis，0 新增 | +1 | +1（还要 ZK/KRaft） |
| 消费组/ACK | ✅ | ✅ | ✅ |
| 持久化 | 中（AOF） | 强 | 强 |
| 单机运维 | 极简 | 中 | 重 |
| 适用规模 | 演示级 / 中小 | 中小 | 大规模 |

本项目只有“退款执行、通知、超时”三类事件，量级在万级/天，Streams 的 consumer group + pending 足够。
**迁移路径**：事件封装在 `shared/events`，换 Kafka 只改这一层。

---

## 5. 统一约定（比选型更重要）

### 5.1 超时
- **禁止无超时调用**。HTTP 客户端默认超时必须显式设置，gRPC 必须传 `timeout=`。
- 超时预算逐层递减：入口 30s → chat 25s → agent 20s → 工具 3s，避免“下层比上层还长”。

### 5.2 重试
- 只对**幂等**操作重试；写操作靠幂等键，而不是重试。
- 重试必须带抖动，最多 3 次；重试要计入指标（`retry_total`）。

### 5.3 幂等
- HTTP 写接口：`Idempotency-Key` 头 + `idempotency_keys` 表
- 业务：`tickets(tenant_id, idem_key)` 唯一
- 执行：`refunds(tenant_id, idem_key)` 唯一
- 事件消费：`event_id` 去重表

### 5.4 错误模型映射（gRPC → HTTP）
| gRPC code | HTTP | 场景 |
|---|---|---|
| `INVALID_ARGUMENT` | 400 | 参数错 |
| `NOT_FOUND` | 404 | 文档/租户不存在 |
| `PERMISSION_DENIED` | 403 | 跨租户 |
| `RESOURCE_EXHAUSTED` | 429 | 限流/配额 |
| `DEADLINE_EXCEEDED` | 504 | 检索超时 |
| `UNAVAILABLE` | 503 | 下游不可用 |

### 5.5 链路标识
- `x-request-id`：入口生成，全链路透传
- `x-tenant-id`：JWT 解析后注入（用户不能伪造）
- `traceparent`：W3C 标准，OTel 自动传播；gRPC 走 metadata
- 日志里三者必须同时出现，否则无法排障

### 5.6 契约治理
- REST：OpenAPI 由 FastAPI 自动生成，CI 做一次契约冒烟
- gRPC：`proto` 包名带版本（`knowledge.v1`），字段只增不删，废弃字段用 `reserved`

---

## 6. 三条必须遵守的架构规则

1. **服务之间禁止互相 import**，只能走 HTTP/gRPC；CI 用 import-linter 检查
2. **禁止跨服务直连数据库**，跨服务查询用 API 组合 + 快照字段
3. **禁止在同步链路里做重活**（embedding、批量解析）→ 一律进队列，由 worker 异步做
