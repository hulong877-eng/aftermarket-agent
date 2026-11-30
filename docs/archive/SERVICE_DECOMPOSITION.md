> **已废弃**：本文描述的是微服务版本设计，当前架构为单进程模块化单体，模块间为进程内调用，见 ADR-0006。保留仅作设计演进记录。

# P1 服务拆分决策（Service Decomposition）

> 原则：**拆到"能独立部署、能独立扩容、故障能隔离"为止，多一步都不拆。**
> 单人 8 周项目，拆过头的代价（分布式事务、联调成本）远大于收益。

---

## 1. 五条拆分原则

| # | 原则 | 落到本项目 |
|---|---|---|
| 1 | **按业务能力（限界上下文）** | 会话 / 工单 / 订单 / 知识 / 入口，各自一个上下文 |
| 2 | **按数据所有权** | 每个服务独占自己的表，**禁止跨服务直连数据库** |
| 3 | **按伸缩特征** | SSE 长连接（chat）、CPU 密集（knowledge 向量化）、IO（order mock）分开 |
| 4 | **按故障隔离** | 知识检索挂了不能拖垮下单；模型 API 挂了不能拖垮查单 |
| 5 | **按"是否值得独立部署"** | 一个进程能搞定且不会独立扩容的，就不拆 |

---

## 2. 拆分结果（5 业务服务 + 1 worker）

| 服务 | 职责 | 独占数据 | 对外接口 | 依赖 | 伸缩 | 故障影响 |
|---|---|---|---|---|---|---|
| **gateway** | 入口、JWT、租户、配额、审计入口 | `idempotency_keys`（前缀） | REST 全量 | 无（只校验） | 水平扩 | 全站不可用 |
| **chat** | 会话、消息、SSE 桥接、断线续传 | `conversations`、`messages` | REST + SSE | gateway、agent | 按连接数扩 | 聊天不可用，工单仍可用 |
| **agent** | P2 运行时、工具编排、trace 上报 | 无业务表（只存 trace 引用） | 内部 HTTP(SSE) | knowledge(gRPC)、ticket、order、模型 API | 按 QPS 扩 | 聊天降级为转人工 |
| **ticket** | 工单状态机、审批、审计、超时扫描 | `tickets`、`ticket_events`、`approvals`、`audit_logs`、`outbox` | REST（内部/后台） | 无（发事件） | 中等 | 无法建单/审批，查询仍可 |
| **order** | 订单、物流、支付 mock | `orders`、`shipments`、`refunds` | REST（内部） | 无 | 低 | 查单失败 → 降级话术 |
| **knowledge** | 文档、切分、向量检索、ingest 接收 | `documents`、`chunks` + Chroma | **gRPC** + 内部 REST | Chroma、embedding | CPU 密集，按核扩 | 咨询降级为"转人工" |
| **worker** | 退款执行、通知、超时升级、ingest 解析 | 无（消费事件/任务） | 无 | Redis、ticket、order、knowledge | 按队列深度扩 | 任务延迟，不影响在线 |

**基础设施**：Nginx（边缘）、Postgres、Redis、Chroma、Prometheus/Grafana/Jaeger。

---

## 3. 调用拓扑

```
浏览器 ──HTTPS/SSE──▶ Nginx ──▶ gateway ──┬──▶ chat ──SSE──▶ agent ──gRPC──▶ knowledge
                                          │                    │
                                          │                    ├──HTTP──▶ order
                                          │                    └──HTTP──▶ ticket
                                          │
                                          └──▶ ticket（后台/审批）

ticket ──outbox──▶ Redis Stream ──▶ worker ──HTTP──▶ order
                                      └──────HTTP──▶ ticket（回写）
```

| 链路 | 协议 | 理由 |
|---|---|---|
| 浏览器 → gateway | REST + SSE | 浏览器兼容性 |
| gateway → chat | HTTP | 简单、同机房 |
| chat → agent | HTTP + SSE | 流式转发，不引入额外编解码 |
| **agent → knowledge** | **gRPC** | 高频、强类型、deadline（ADR-0002） |
| agent → order/ticket | HTTP | 低频、CRUD 型，gRPC 收益小 |
| ticket → worker | Redis Stream | 异步、削峰、至少一次 |
| 所有服务 → DB | 各自独占 | 禁止跨库 |

---

## 4. 数据边界（最重要的一条）

**规则：一个表只有一个属主，别的服务只能通过 API 读。**

| 表 | 属主 | 其他服务如何拿到 |
|---|---|---|
| `conversations` / `messages` | chat | agent 通过请求参数拿到上下文；不直读 |
| `tickets` / `ticket_events` / `approvals` | ticket | 其他服务调 API |
| `orders` / `shipments` / `refunds` | order | agent/ticket 调 API |
| `documents` / `chunks` | knowledge | 只通过 gRPC Search |
| `audit_logs` | ticket（统一审计） | 只写不改，查询走 API |
| `outbox` | ticket | worker 只读消费 |

**跨服务查询怎么做**：API 组合 + 必要的冗余快照字段。

- `tickets` 里存 `order_no`、`amount_snapshot`——建单时的快照，避免每次回查订单；
- 后台"工单列表带订单状态"：ticket 返回快照，前端再按需调 order 刷新；
- **不做跨库 JOIN**，也不搞"共享库"。

---

## 5. 事务边界

| 操作 | 边界 | 做法 |
|---|---|---|
| 建工单 + 写事件 + 写 outbox | **ticket 本地事务** | 一个事务内完成，保证"有单必有事件" |
| 审批通过 → 触发退款 | 跨服务 | outbox 事件 + worker 消费，消费幂等 |
| 退款执行 + 回写工单 | 跨服务 | worker 调 order 退款（幂等键），成功后调 ticket 回写；失败补偿 |
| 文档上传 → 解析 → 入库 | 跨进程 | knowledge 接收返回 job_id，worker 异步解析 |

**不做什么**：不做 2PC、不引入分布式事务框架。用 outbox + 幂等 + 补偿讲清楚即可。

---

## 6. 为什么这样拆（逐条辩护）

**chat 与 agent 为什么要分开？**
- 伸缩特征不同：chat 吃连接数（1 万连接可能只有 10 QPS），agent 吃 CPU/等待模型
- 故障隔离：模型 API 挂了，chat 还能读历史、还能转人工
- 部署独立：agent 改 prompt/工具不用重启 SSE 连接

**ticket 与 order 为什么分开？**
- ticket 是**状态机 + 审批**，order 是**外部系统适配器**（mock OMS/WMS/Pay）
- order 随时可能换成真实接口，ticket 的业务规则不应跟着改
- 故障时：订单查询挂了，已创建的工单仍然能审批（用快照数据）

**knowledge 为什么单独？**
- CPU 密集（embedding、切分），需要独立扩核
- 技术可替换（Chroma → pgvector），不影响业务服务
- 安全边界：知识库按租户隔离，独立服务更容易做权限收敛

**gateway 为什么单独？**
- 横切关注点（JWT、租户、配额、审计入口）集中一处，避免每个服务重复实现
- 面试可讲：为什么 Nginx 不够（它不认识租户）

---

## 7. 不拆什么（反例同样重要）

| 候选 | 决定 | 理由 |
|---|---|---|
| auth 独立服务 | ❌ 合并进 gateway | 只有 JWT 签发/校验，拆出去就是多一次网络调用 |
| notification 独立服务 | ❌ 合并进 worker | 只有 mock 邮件/短信，没有独立伸缩需求 |
| 审计独立服务 | ❌ 合并进 ticket | 审计与工单同事务写入，拆开就要分布式事务 |
| chat 再拆"会话"和"消息" | ❌ 一个服务两张表 | 永远一起读写，拆开是分布式单体 |
| knowledge 再拆"入库"和"检索" | ❌ 同镜像不同命令 | 共享 Chroma 与切分逻辑；用 worker 命令区分 |
| 每个服务一个数据库实例 | ❌ 共用一个 Postgres | 单人项目运维成本高；用 schema/表属主隔离，写清"未来可拆库" |

---

## 8. 实施顺序：先模块化单体，再抽服务

不要第一天就起 6 个容器——联调会把你拖死。推荐顺序：

| 阶段 | 形态 | 目的 |
|---|---|---|
| 第 1—2 周 | **模块化单体**：一个 FastAPI 进程，内部按 `chat/agent/ticket/order/knowledge` 分目录，各有自己的表与接口 | 先把业务跑通，接口契约稳定 |
| 第 3 周 | 抽出 **knowledge**（gRPC） | 独立部署、独立扩核，验证 gRPC 那条链路 |
| 第 4 周 | 抽出 **ticket + worker**（含 outbox） | 验证异步与状态机 |
| 第 5 周 | 抽出 **chat**（SSE 独立部署） | 验证长连接与断线续传 |
| 第 6 周 | 抽出 **gateway** 与 **order** | 边缘与外部适配器分离 |
| 第 7 周 | 可观测 + 压测 + 故障演练 | 证明拆分的价值 |

**为什么这样排**：每一步都能独立回滚（把服务调用改回进程内函数），不会出现"拆到一半跑不起来"。

---

## 9. 怎么证明拆得对（验收）

| 验证 | 方法 | 通过标准 |
|---|---|---|
| 独立部署 | 单独 `docker compose up knowledge` | 其他服务降级但不崩 |
| 独立扩容 | `docker compose up --scale agent=3` | QPS 上升，chat 不受影响 |
| 故障隔离 | 停 order，发聊天请求 | 聊天可用，工具失败转人工 |
| 数据隔离 | 跨租户查询脚本 | 0 条越权数据 |
| 契约稳定 | 改 agent 内部实现 | chat/ticket 不用改 |

---

## 10. 代码结构（monorepo）

```
aftermarket-agent/
├── proto/                    # gRPC 契约
├── services/
│   ├── gateway/              # app/ + Dockerfile
│   ├── chat/
│   ├── agent/                # 依赖 p2-runtime 包
│   ├── ticket/
│   ├── order/
│   └── knowledge/            # gRPC + REST
├── shared/
│   ├── db/                   # 连接、迁移、租户过滤
│   ├── auth/                 # JWT、角色
│   ├── events/               # outbox、stream 封装
│   └── obs/                  # 日志、指标、trace
├── worker/                   # 独立镜像（复用 services 的 handler）
├── db/migrations/            # Alembic
├── deploy/                   # nginx.conf、compose、prometheus
└── tests/                    # 契约测试、集成测试、chaos 脚本
```

**依赖规则**（用 import-linter 或 CI 检查）：

- `services/*` 之间**禁止互相 import**，只能走 HTTP/gRPC
- `shared/*` 可以被所有服务依赖，但不得依赖任何 `services/*`
- `agent` 依赖 `p2-runtime`（P2 项目），不依赖其他业务服务
