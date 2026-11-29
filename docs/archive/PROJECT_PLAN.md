> ⚠️ **已归档**：早期计划，已被 SYSTEM_DESIGN.md 取代。请以 `SYSTEM_DESIGN.md`（概要）+ `FINAL_DESIGN.md`（细化）为准。

# P1 项目计划：电商售后 Agent 平台（可部署 · 多租户 · 微服务）

> 版本 v1.0 · 2026-11-28
> 定位：一个**单机可部署、多人可用**的售后 Agent 产品，用真实工程手段展示后端能力，而不是"加聊天框的 CRUD"。

---

## 0. 一页摘要

| 项 | 内容 |
|---|---|
| 目标用户 | 中小电商商家（租户）的售后客服团队 + 他们的消费者 |
| 核心能力 | 政策咨询、订单/物流查询、退款/退货/换货工单、大额审批、转人工 |
| 形态 | Web 聊天 + 客服工作台（工单列表/审批） |
| 技术形态 | 5 个业务服务 + 3 个基础设施 + 反向代理 + 可观测栈，Docker Compose 单机部署 |
| 规模目标 | **100 并发 SSE 会话**、50 RPS 读接口、单租户 1 万条会话/月配额 |
| 工期 | 8 周（含 1 周缓冲），约 180—250 小时 |
| 难度自评 | **7/10**：编码 4/10，分布式一致性与"像真的" 8/10 |
| 最大风险 | 范围膨胀、SSE 并发、单机资源不足、把 Agent 写进业务服务 |

**一句话**：这不是"做一个聊天机器人"，是"做一个能承载多租户、能审计、能在故障下退化的售后系统，Agent 只是它的一等公民而不是全部"。

---

## 1. 能力边界（先划死，防膨胀）

### 做

- 多租户：租户注册、数据隔离、按租户配额与限流
- 售后主链路：咨询 → 查单 → 建单 → 审批 → 退款 → 通知
- 真实工程实践：迁移、健康检查、重启策略、TLS、审计、指标、追踪
- 故障演练：支付超时、订单服务宕机、Redis 抖动
- 压测：100 并发 SSE、50 RPS 读

### 不做（写进 README 的 Non-goals）

- 不接真实支付/物流/短信，全部 mock，但**可注入超时与失败**
- 不做商品、库存、营销、优惠券（与售后无关）
- 不做移动端/小程序，Web 够用
- 不做 K8s 集群（单机 Compose；给出迁移到 k3s 的差异说明）
- 不追求"百万级"，明说这是**演示级规模**，不是生产容量
- 不做自研模型/微调，用 DeepSeek API

---

## 2. 目标用户与核心场景

| 角色 | 场景 | 系统要保证 |
|---|---|---|
| 消费者 | 问政策、查物流、申请退款 | 回答有依据、进度可查、不重复退款 |
| 客服（agent 角色） | 接手复杂工单、补充备注 | 工单时间线完整、可追溯 |
| 主管（supervisor） | 审批大额退款 | 审批留痕、金额阈值生效 |
| 平台管理员 | 建租户、看配额与用量 | 租户隔离、配额可控 |

---

## 3. 预期效果（可演示 + 可量化）

### 3.1 演示清单（10 分钟版）

1. 两个租户同时在线，A 租户无法看到 B 租户任何数据（403 + 审计）
2. 消费者问"七天无理由怎么算" → 回答带知识库来源
3. 查物流 → 调 2 个工具 → 展示"已签收 + 时间"
4. 150 元退款 → 自动通过 → 状态 REFUNDED
5. **重复提交** → 命中幂等 → 提示已处理，只退一笔
6. 800 元退款 → WAIT_APPROVAL → 主管批准 → 执行成功
7. 关停 order-service → 查物流 → Agent 降级并转人工（不 500）
8. 打开 Grafana：QPS、P95、SSE 连接数、工具失败率
9. 打开 Jaeger：一次请求跨 5 个服务的完整链路

### 3.2 量化目标（单机，8 核 16G）

| 指标 | 目标 | 测法 |
|---|---|---|
| SSE 并发会话 | 100 条同时在线 | k6 脚本，保持 120s |
| 首 token 延迟 | P95 < 2.5s | 含模型 API，如实上报 |
| CRUD 接口 | P95 < 150ms | k6，50 RPS |
| 退款幂等 | 1000 次重复请求只产生 1 条 refund | 自动化脚本 |
| 故障降级 | 依赖宕机时错误率 < 5%（返回降级话术） | chaos 脚本 |
| 数据隔离 | 跨租户访问 0 成功 | 安全用例集 |

> 数字都要有原始报告（k6 summary、Grafana 截图），不许编。

---

## 4. 总体架构

```
                     ┌─────────────┐
   浏览器 ──TLS──▶   │  Nginx      │  反向代理 / TLS / SSE 调优 / IP 限流
                     └──────┬──────┘
                            │
                     ┌──────▼──────┐
                     │  gateway    │  JWT 校验 / 租户解析 / 配额 / 审计入口
                     └──┬───────┬──┘
             ┌──────────┘       └──────────┐
             ▼                             ▼
    ┌────────────────┐            ┌────────────────┐
    │ chat-service   │            │ ticket-service │
    │ 会话/SSE/恢复   │            │ 状态机/审批/审计│
    └───────┬────────┘            └───────┬────────┘
            │ HTTP(SSE)                   │ Redis Stream
            ▼                             ▼
    ┌────────────────┐            ┌────────────────┐
    │ agent-service  │            │ worker         │
    │ P2 运行时+工具  │            │ 退款/通知/超时  │
    └───┬────────┬───┘            └────────────────┘
        │        │
        ▼        ▼
 ┌───────────┐ ┌──────────────┐
 │ knowledge │ │ order-service│  mock OMS/WMS/Pay
 └─────┬─────┘ └──────┬───────┘
       │              │
   Chroma         Postgres
```

**通信原则**

- 同步：HTTP/JSON（httpx），一律带超时与重试上限；禁止链路里出现无超时调用
- 内部高频检索：**agent → knowledge 使用 gRPC**（见 ADR-0002），metadata 透传租户/trace，deadline 3s
- 异步：Redis Streams（consumer group），用于退款执行、通知、超时升级
- 外部不可控（模型 API、支付 mock）：必须可降级，失败不穿透到用户
- 服务发现：Compose 内置 DNS（`http://order-service:8000`）
- 契约：每个服务导出 OpenAPI，CI 里做一次契约冒烟

---

## 5. 技术选型（含理由与替代方案）

| 层 | 选型 | 理由 | 替代 |
|---|---|---|---|
| 语言/框架 | Python 3.11 + FastAPI | 异步、SSE 友好、OpenAPI 自带 | Go（性能好但开发慢） |
| 反向代理 | Nginx 1.27 | 静态拓扑下配置透明、SSE 调优可讲、面试辨识度高 | Traefik（服务频繁上下线时才值） |
| 网关服务 | 自写 FastAPI `gateway` | 展示 JWT/租户/配额逻辑，可被追问实现 | Kong（重，黑盒多） |
| 内部 RPC | gRPC + protobuf（仅 agent→knowledge） | 强类型、deadline、metadata，一条链路可讲深 | 全 HTTP（少一个亮点，但更简单） |
| 数据库 | PostgreSQL 16 | 事务、唯一约束、RLS 可讲 | MySQL（RLS 弱） |
| ORM/迁移 | SQLAlchemy 2.0 + Alembic | 显式事务、迁移可讲 | 裸 SQL |
| 缓存/队列 | Redis 7（Streams） | 一套组件兼顾会话/限流/队列 | RabbitMQ（多一个组件） |
| 向量库 | Chroma（server 模式） | 独立容器，可讲检索服务 | pgvector（少一个组件，但检索能力弱） |
| 模型 | DeepSeek API | 便宜、稳定 | 本地模型（无 GPU 不可行） |
| 可观测 | Prometheus + Grafana + Jaeger + OTel | 指标/追踪齐全，面试可讲 | 只用日志（弱） |
| 部署 | Docker Compose | 单机可复现，符合"真实部署"的最小形态 | k3s（加分但耗时） |
| 压测 | k6 | 脚本化、报告好看 | locust |

**为什么不用 K8s**：单节点 k3s 能跑，但会吃掉 2—4GB 内存并增加调试成本；Compose 已能展示"编排、健康检查、依赖顺序、滚动重启"。README 里给出迁移差异说明即可。

---

## 6. 服务契约与分布式设计

### 6.1 同步调用规范

| 项 | 规范 |
|---|---|
| 超时 | 连接 1s / 读 3s（模型流式单独 60s） |
| 重试 | 只对幂等 GET 重试 2 次，指数退避 + 抖动 |
| 熔断 | 连续 5 次失败，30s 内快速失败（简化实现） |
| 透传 | `X-Tenant-Id`、`X-Request-Id`、`X-Trace-Id` 全链路透传 |

### 6.2 异步与一致性

- **Outbox**：业务事务内写 `outbox`，后台轮询投递到 Redis Stream，保证"至少一次"
- **消费幂等**：`refunds(tenant_id, idem_key)` 唯一约束兜底；worker 重复消费返回原结果
- **Saga（简化）**：退款失败 → 重试 2 次 → 置 `REFUND_FAILED` → 自动建"转人工"任务；不做跨库两阶段提交
- **补偿**：所有补偿动作必须幂等；补偿失败进死信 + 告警

### 6.3 幂等三层（面试重点）

1. HTTP 层：`Idempotency-Key` 头 + `idempotency_keys` 表
2. 业务层：`tickets(tenant_id, idem_key)` 唯一
3. 执行层：`refunds(tenant_id, idem_key)` 唯一

---

## 7. 数据架构

- **Postgres**：门店/用户/会话/消息/工单/事件/审批/订单/物流/退款/文档/审计/outbox（见 `db/schema.sql`）
- **Redis key 设计**：
  - `session:{tenant}:{conv}`：会话热数据，TTL 30min
  - `quota:{tenant}:{yyyymm}`：配额计数
  - `rl:{tenant}:{route}:{window}`：限流
  - `stream:events`：事件流；`stream:dead`：死信
- **Chroma**：collection 按租户隔离（`kb_{tenant}`），避免跨租户检索污染
- **迁移与种子**：Alembic 版本化；`seed` 脚本生成 3 个租户、20 个订单、50 条知识片段

---

## 8. 多租户与多用户

| 维度 | 方案 |
|---|---|
| 数据隔离 | 所有表带 `tenant_id`；仓储层强制注入过滤；**进阶**：Postgres RLS 兜底 |
| 身份 | JWT（access 15min + refresh 7d）；claims: sub/tenant/role |
| 配额 | Redis 月计数；超限 429 并提示升级 |
| 限流 | 令牌桶，按租户 + 路由 |
| SSE 并发 | 每租户最大 50 条；超出排队或拒绝；断线用 `Last-Event-ID` 续传 |
| 审计 | 所有写操作落 `audit_logs`，带 trace_id |

---

## 9. 部署与编排

### 9.1 容器清单与资源预算（单机 8C16G）

| 容器 | 内存预算 | 说明 |
|---|---|---|
| nginx | 30MB | 80/443，自签证书，SSE 透传 |
| gateway | 150MB | 2 workers |
| chat-service | 200MB | SSE 长连接 |
| agent-service | 300MB | 模型调用 + 工具 |
| ticket-service | 200MB | 状态机 |
| order-service | 120MB | mock |
| knowledge-service | 400MB | 含 embedding 模型（CPU） |
| worker | 150MB | 2 并发 |
| postgres | 512MB | shared_buffers 256MB |
| redis | 128MB | maxmemory 256MB |
| chroma | 256MB | |
| prometheus+grafana+jaeger | 600MB | 可只开 2 个 |
| **合计** | **≈ 3.2GB** | 留足余量 |

### 9.2 编排要点

- 每个服务：`healthcheck` + `restart: unless-stopped` + `depends_on: condition: service_healthy`
- 迁移作为一次性 job（`migrate` 服务），API 启动前完成
- 数据卷：`pgdata`、`redisdata`、`chromadata`；日志用 json-file + 轮转
- 环境变量走 `.env`（不进 git），生产用 secrets 说明
- `Makefile`：`make up / down / logs / migrate / seed / test / load`

### 9.3 可选加分：k3s 迁移说明

若时间允许，用 k3s 单节点跑同一套镜像，写一页差异：Deployment/Service/Ingress/ConfigMap/Secret/Probe/HPA。不做也能讲清楚"为什么 Compose 足够"。

---

## 10. 可观测性与运维

| 维度 | 实现 |
|---|---|
| 日志 | 结构化 JSON，含 trace_id；`docker compose logs` 可查 |
| 指标 | Prometheus：QPS、P95、错误率、SSE 连接数、LLM tokens、工具失败率 |
| 追踪 | OTel → Jaeger：gateway→chat→agent→tool→db 全链路 |
| 告警 | Grafana 告警规则（错误率 >5%、P95 >1s、SSE 掉线率） |
| 演练 | `chaos.sh`：停依赖、注入超时、Redis 抖动，记录降级表现 |

---

## 11. 安全

- 密码 Argon2；JWT 签名密钥轮换说明
- 所有入参 Pydantic 校验；SQL 全参数化
- 租户隔离双保险（应用层 + RLS）
- 审计不可篡改（哈希链，复用 P2 的实现）
- CORS 白名单；上传文件类型/大小限制
- 秘钥不进仓库；`.env.example` 只放占位符

---

## 12. 非功能目标（SLO）

| SLO | 目标 | 未达标时的降级 |
|---|---|---|
| 可用性（演示期） | 99%（单机，允许重启） | 健康检查 + 自动重启 |
| 聊天首 token | P95 < 2.5s | 超时提示"正在排队" |
| 写接口 | P95 < 200ms | 无 |
| 退款一致性 | 0 重复退款 | 三层幂等 + 对账脚本 |
| 故障降级 | 依赖宕机错误率 <5% | 熔断 + 兜底话术 + 转人工 |

---

## 13. 实施计划（8 周）

| 里程碑 | 周 | 交付 | 验收标准 |
|---|---|---|---|
| M0 契约 | 0.5 | OpenAPI 草案、DB schema、服务边界 | 评审通过，接口不再大改 |
| M1 骨架 | 1 | Compose + Nginx + gateway + 迁移 | `make up` 后全服务 healthy，登录拿到 JWT |
| M2 业务底座 | 2—3 | order/ticket/knowledge 三服务 + 种子数据 | 不接 Agent 也能跑通建单→审批→退款脚本 |
| M3 Agent 接入 | 4 | agent-service 接 P2 运行时 + 5 工具 + SSE + **gRPC 检索客户端** | 聊天页可流式回答，工具调用可追踪；gRPC 冒烟通过（否则按 ADR-0002 回退 HTTP） |
| M4 异步一致性 | 5 | outbox + worker + 幂等 + 补偿 | 1000 次重复退款只退 1 笔；支付超时能转人工 |
| M5 可观测与压测 | 6 | Prometheus/Grafana/Jaeger + k6 报告 | 100 SSE 并发、50 RPS 达标 |
| M6 打磨 | 7 | 演示脚本、故障演练、README、架构图 | 10 分钟演示不卡壳 |
| 缓冲 | 8 | 修 bug、补边界 | — |

**每周五必须有一次可演示产出**，否则砍范围不延期。

---

## 14. 风险与对策

| 风险 | 概率 | 影响 | 对策 |
|---|---|---|---|
| 范围膨胀 | 高 | 延期 | 严格 Non-goals；新需求进 backlog 不插队 |
| SSE 并发写错 | 中 | 演示崩 | 先做单连接流式，再压 100 并发；断线续传必须做 |
| 单机内存不够 | 中 | 服务 OOM | 资源限额 + 关掉 Jaeger 只留 Prometheus |
| 分布式一致性过度设计 | 中 | 卡住 | 只用 outbox + 幂等 + 补偿，不做 2PC |
| Agent 逻辑混进业务服务 | 高 | 架构讲不清 | Agent 只调 API，不碰状态；代码评审卡这条 |
| 模型 API 不稳定 | 中 | 演示失败 | 录制回放兜底（复用 P2 的 fixture） |
| gRPC 拖慢 M3 | 中 | 延期 | **4 天止损线**（ADR-0002）：未跑通即回退 HTTP，保留下 proto 作为设计说明 |

---

## 15. 与 P2 / P3 的边界

```
P2（运行时）  ← agent-service 直接依赖其 Python 包
P1（产品）    ← 只管业务；产出 trace / 指标
P3（评测）    ← 消费 P1、P2 的 trace 与数据集
```

- P1 **不实现** Agent 循环、上下文预算、工具协议——全部来自 P2
- P1 只提供"工具适配器"（HTTP 客户端）和"业务提示词"
- P1 的每次问答都把 trace 推给 P3，作为评测样本来源

---

## 16. 交付物清单

- 源码（5 服务 + worker）+ `docker-compose.yml` + `Makefile`
- `docs/`：架构图、ADR（关键决策记录）、API 文档
- 压测报告（k6 summary）、Grafana 截图、Jaeger 截图
- 故障演练记录（3 个场景）
- 演示脚本 + 种子数据
- 简历 bullet（数字来自真实报告）

---

## 17. 需要你拍板的四件事

1. **网关形态**：Nginx（边缘）+ 自写 gateway（鉴权/配额）（推荐） vs Traefik vs Kong
2. **租户隔离强度**：应用层过滤（快） vs 应用层 + Postgres RLS（面试加分，多 2 天）
3. **可观测栈**：Prometheus + Grafana + Jaeger 全上（+600MB） vs 只上 Prometheus + 结构化日志
4. **是否做 k3s 加分项**：做（+1 周，风险高） vs 不做（README 讲清差异）
