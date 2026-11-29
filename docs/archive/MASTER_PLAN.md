> ⚠️ **已归档**：合并版，与 SYSTEM_DESIGN.md 重复。请以 `SYSTEM_DESIGN.md`（概要）+ `FINAL_DESIGN.md`（细化）为准。

# P1 主文档：电商售后 Agent 平台（合并版）

> 版本 v1.1 · 2026-11-28
> 本文合并了 `PROJECT_PLAN.md`、`SERVICE_DECOMPOSITION.md`、`COMMUNICATION.md`、`ADR-0002`、`design.md`。
> 细节以各分册为准，本文是可独立阅读的总纲 + 缺口分析。

---

# 第一部分 · 项目定义

## 1.1 一句话

一个**单机可部署、多租户可用**的电商售后 Agent 产品：消费者聊天咨询/查单/申请退款，客服处理工单，主管审批大额退款；后端用真实工程手段（微服务、容器编排、网关、数据库、异步事件、可观测）实现，Agent 只做意图与编排。

## 1.2 目标与非目标

**做**

- 多租户隔离、配额、限流、审计
- 售后主链路：咨询 → 查单 → 建单 → 审批 → 退款 → 通知
- 真实工程实践：迁移、健康检查、重启策略、TLS、指标、追踪
- 故障演练：支付超时、依赖宕机、Redis 抖动
- 压测：100 并发 SSE、50 RPS 读

**不做（Non-goals）**

- 不接真实支付/物流（mock，但可注入超时与失败）
- 不做商品/库存/营销/优惠券
- 不做移动端，Web 够用
- 不上 K8s（Compose 为主，README 写迁移差异）
- 不追百万级，明说演示级规模
- 不自研/微调模型

## 1.3 预期效果

**演示（10 分钟）**

1. 双租户隔离：A 看不到 B 的数据（403 + 审计）
2. 政策咨询 → 带来源回答
3. 查物流 → 两个工具 → “已签收”
4. 150 元退款 → 自动通过 → REFUNDED
5. 重复提交 → 幂等命中，只退一笔
6. 800 元退款 → 待审批 → 主管批 → 成功
7. 停 order-service → 降级转人工，不 500
8. Grafana：QPS/P95/SSE 连接数
9. Jaeger：一次请求跨 5 服务

**量化目标（8C16G 单机）**

| 指标 | 目标 |
|---|---|
| SSE 并发 | 100 条在线 120s |
| 首 token | P95 < 2.5s（含模型 API） |
| CRUD | P95 < 150ms @50RPS |
| 退款幂等 | 1000 次重复只产生 1 条 refund |
| 故障降级 | 依赖宕机错误率 < 5% |
| 租户隔离 | 跨租户 0 成功 |

---

# 第二部分 · 架构

## 2.1 拓扑

```
浏览器 ──HTTPS/SSE──▶ Nginx ──▶ gateway ──┬──▶ chat ──SSE──▶ agent ──gRPC──▶ knowledge
                                          │                    ├──HTTP──▶ order
                                          │                    └──HTTP──▶ ticket
                                          └──▶ ticket（后台/审批）

ticket ──outbox──▶ Redis Stream ──▶ worker ──HTTP──▶ order / ticket
```

## 2.2 服务清单

| 服务 | 职责 | 独占数据 | 伸缩特征 | 故障影响 |
|---|---|---|---|---|
| gateway | JWT、租户、配额、审计入口 | 幂等键 | 水平扩 | 全站不可用 |
| chat | 会话、消息、SSE 桥接、续传 | conversations、messages | 按连接数 | 聊天不可用，工单仍可用 |
| agent | P2 运行时、工具编排、trace | 无业务表 | 按模型 QPS | 降级转人工 |
| ticket | 状态机、审批、审计、outbox | tickets、events、approvals、audit | 中 | 不能建单，查询仍可 |
| order | 订单/物流/支付 mock | orders、shipments、refunds | 低 | 查单失败 → 降级 |
| knowledge | 文档、切分、检索、ingest | documents、chunks + Chroma | CPU 密集 | 咨询降级 |
| worker | 退款执行、通知、超时、解析 | 无（消费） | 按队列深度 | 延迟，不影响在线 |

基础设施：Nginx、Postgres、Redis、Chroma、Prometheus/Grafana/Jaeger。

## 2.3 拆分原则与边界

1. 按业务能力（限界上下文）拆
2. 按数据所有权：一表一主，禁止跨服务直连 DB
3. 按伸缩特征：SSE / CPU 密集 / IO 分开
4. 按故障隔离：知识挂了不能拖垮建单
5. 不值得独立部署的合并：**不拆 auth、notification、审计**；不拆 chat 的会话/消息；不拆库

## 2.4 数据边界

- 一表一主；跨服务查询用 **API 组合 + 快照字段**（`tickets.order_no`、`amount_snapshot`）
- 不做跨库 JOIN、不搞共享库
- 表结构见 `db/schema.sql`：租户/用户/会话/消息/工单/事件/审批/订单/物流/退款/文档/chunk/审计/outbox/幂等键

## 2.5 事务边界

| 操作 | 边界 | 做法 |
|---|---|---|
| 建单 + 事件 + outbox | ticket 本地事务 | 同事务写入 |
| 审批通过 → 退款 | 跨服务 | outbox + worker + 幂等 |
| 退款 + 回写 | 跨服务 | 幂等键 + 补偿 |
| 上传 → 解析 → 入库 | 跨进程 | job_id + 异步 worker |

不做 2PC；一致性 = **outbox + 幂等 + 补偿**。

---

# 第三部分 · 通信选型

| 链路 | 技术 | 超时 | 重试 | 幂等 |
|---|---|---|---|---|
| 浏览器 → Nginx | HTTPS + HTTP/1.1 + SSE | SSE 3600s | — | — |
| Nginx → gateway | HTTP/1.1 JSON | 30s | 不重试 | GET |
| gateway → chat | HTTP/1.1 JSON | 1s/5s | 不重试 | GET |
| chat → agent | HTTP + SSE | 90s | **不重试** | request_id |
| **agent → knowledge** | **gRPC/HTTP2 + protobuf** | **3s**（Ingest 30s） | 1 次（UNAVAILABLE） | 只读 |
| agent → order | HTTP JSON | 2s | GET 1 次 | GET |
| agent → ticket | HTTP JSON | 3s | 不重试 | Idempotency-Key |
| ticket → worker | Redis Stream | 500ms | outbox 补投 | event_id |
| worker → order（退款） | HTTP JSON | 5s | 3 次退避 | refund idem_key |
| worker → ticket（回写） | HTTP JSON | 3s | 3 次 | event_id |
| 服务 → Postgres | PG 协议 + 连接池 | statement_timeout 2s | 不重试事务 | 事务 |
| 服务 → Redis | RESP | 300ms | 缓存不重试 | — |
| knowledge → Chroma | HTTP | 2s | 1 次 | 只读 |
| 全部 → OTel | OTLP gRPC | 1s | best-effort | — |

**规则**

- 禁止无超时调用；超时预算逐层递减：30s → 25s → 20s → 3s
- 只对幂等操作重试；写操作靠幂等键
- 服务间禁止互相 import；CI 用 import-linter 卡
- 跨服务禁止直连数据库
- 同步链路禁止做重活（embedding、批量解析进队列）

**gRPC 的边界（ADR-0002）**：只用于 agent→knowledge，三个方法 `Search/Ingest/Health`；metadata 传 `x-tenant-id`/`x-trace-id`；stub 预生成提交；**4 天止损线，未达标回退 HTTP**。

---

# 第四部分 · Agent 设计

## 4.1 薄 Agent 原则

Agent 只做四件事：意图识别、工具编排、话术与引用、拒答与转人工。
**不碰**：订单状态、退款金额计算、审批判断——全部调服务接口。

## 4.2 工具（5 个）

| 工具 | 后端 | 约束 |
|---|---|---|
| search_policy | knowledge(gRPC) | 空结果必须说“没有依据” |
| get_order | order | 只能查本租户 |
| get_shipment | order | 同上 |
| create_ticket | ticket | 幂等键 = 会话+订单+类型 |
| request_refund | ticket | 超阈值进审批；执行幂等 |

## 4.3 与 P2 的边界

- P1 不实现 loop/上下文/工具协议，直接用 P2 的 `AgentRuntime`
- P1 只写“工具适配器（HTTP/gRPC 客户端）+ 业务提示词”
- P1 的 trace 推给 P3 做评测样本

---

# 第五部分 · 多租户、安全、部署、可观测

## 5.1 多租户

- 所有表带 `tenant_id`，仓储层强制注入过滤；进阶用 Postgres RLS 兜底
- JWT：access 15min + refresh 7d；claims: sub/tenant/role
- 配额：Redis 月计数；限流按租户+路由（Nginx 只做 IP 粗限流）
- SSE：每租户上限 50；断线用 `Last-Event-ID` 续传
- 审计：所有写操作落 `audit_logs`，带 trace_id

## 5.2 安全

密码 Argon2；入参 Pydantic 校验；SQL 全参数化；CORS 白名单；上传类型/大小限制；密钥不进仓库；审计哈希链防篡改。

## 5.3 部署

- Nginx（TLS、gzip、SSE 透传、IP 限流）
- 每服务 healthcheck + restart + depends_on healthy
- 迁移作为一次性 job
- 数据卷：pg/redis/chroma
- 资源预算合计约 3.2GB
- `make up/down/logs/migrate/seed/test/load`

## 5.4 可观测

结构化 JSON 日志（含 trace_id）→ Prometheus 指标（QPS/P95/错误率/SSE 连接/工具失败率/token）→ Jaeger 全链路 → Grafana 告警（错误率>5%、P95>1s）→ chaos 脚本演练。

## 5.5 SLO

| SLO | 目标 | 降级 |
|---|---|---|
| 可用性（演示期） | 99% | 健康检查 + 重启 |
| 首 token | P95 < 2.5s | 排队提示 |
| 写接口 | P95 < 200ms | — |
| 退款一致性 | 0 重复 | 三层幂等 + 对账 |
| 故障降级 | 错误率 < 5% | 熔断 + 兜底 + 转人工 |

---

# 第六部分 · 计划与风险

## 6.1 实施顺序：先模块化单体，再抽服务

| 周 | 形态 | 目的 |
|---|---|---|
| 1–2 | 模块化单体（一个 FastAPI，按模块分目录） | 业务跑通、契约稳定 |
| 3 | 抽 knowledge（gRPC） | 独立部署 + 验证 gRPC |
| 4 | 抽 ticket + worker | 异步与状态机 |
| 5 | 抽 chat | SSE 与续传 |
| 6 | 抽 gateway + order | 边缘与适配器 |
| 7 | 可观测 + 压测 + 演练 | 证明拆分价值 |
| 8 | 缓冲 | 修 bug、补边界 |

## 6.2 风险

| 风险 | 对策 |
|---|---|
| 范围膨胀 | Non-goals + 周五必须可演示 |
| SSE 并发写错 | 先单连接，再压 100；断线续传必须做 |
| 单机内存不足 | 资源限额；可关 Jaeger |
| 分布式一致性过度设计 | 只用 outbox + 幂等 + 补偿 |
| Agent 混进业务 | 代码评审卡“Agent 不碰状态” |
| 模型 API 不稳 | 录制回放兜底 |
| gRPC 拖慢 M3 | 4 天止损 |

---

# 第七部分 · 还没考虑的问题（Gap Analysis）

> 这一节是本文档最重要的部分。以下问题目前**没有设计或没有决定**，每一个都可能在实现时返工。

## A. 产品与体验（4 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| A1 | **前端形态没定**：原生 JS 聊天页？React？还是模板渲染？工单后台怎么做？ | 前端占 1–2 周，且 SSE 重连、Markdown 渲染、审批交互全在前端 | M1 前 | 聊天页用原生 JS + SSE（最少依赖）；工单后台用服务端模板或极简 React；**不做设计稿** |
| A2 | **转人工的交接协议**：人工接管后，Agent 的历史上下文怎么给客服？客服回复怎么回到用户？ | 这是“Agent + 人”产品的核心体验，面试常问 | M4 前 | 会话表加 `assigned_to`、`mode=bot/human`；人工接管时把 messages 摘要 + 工单链接给客服；客服回复走同一 SSE 通道 |
| A3 | **用户上传凭证**（退货照片/聊天截图）没设计 | 售后真实场景必然有图片；涉及存储、大小、类型、病毒、EXIF | M4 前 | 只做图片；存 MinIO 或本地卷；限制 5MB；生成缩略图；**不做 OCR** |
| A4 | **多语言/语气**未定义 | 售后话术影响体验；多语言会牵动 prompt 与知识库 | 可延后 | 只做中文；语气在 system prompt 固定；不做多语言 |

## B. 数据与状态（4 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| B1 | **知识库更新/删除/重建**没设计：文档改了，旧 chunk 怎么办？ | 这是 RAG 产品最常见的线上问题 | M3 前 | 文档带 version；更新时先写新 chunk（标记 draft），切换后删旧；删除用软删 + 定时清理 |
| B2 | **数据保留与删除**（会话保留多久？用户要求删除怎么办？） | 合规与隐私；面试会问 | M5 前 | 会话保留 90 天；提供“删除我的数据”接口（软删 + 30 天后硬删）；审计保留 1 年 |
| B3 | **对账与不一致修复**：退款成功了但工单没回写，怎么办？ | 分布式一致性必须有兜底，否则演示时会被问 | M5 前 | 每日对账 job：order 的成功退款 vs ticket 状态；不一致进死信队列 + 告警 + 人工修复入口 |
| B4 | **幂等键设计规则**只说了“会话+订单+类型”，没有冲突策略 | 幂等键设计错会导致“该退的退不了” | M4 前 | 规则：`ticket:{tenant}:{order_no}:{type}`；同键不同参数 → 返回 409 并提示原单；记录参数 hash |

## C. 安全与合规（4 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| C1 | **注册/登录/refresh 轮换/登出撤销**没设计 | JWT 只讲了签发，没讲撤销；面试必问 | M2 前 | 邮箱+密码注册；refresh token 存 Redis（可撤销）；登出删 refresh；access 短过期 |
| C2 | **XSS / CSRF / SSRF** | 聊天内容是用户输入，直接渲染会 XSS；工具参数可能被诱导请求内网（SSRF） | M3 前 | 前端渲染 Markdown 用白名单；CSRF 用 SameSite Cookie + CSRF token；工具只允许白名单域名 |
| C3 | **PII 脱敏与日志**：手机号、地址、订单号写进日志了吗？ | 合规；日志泄露是真实事故 | M5 前 | 日志中间件统一脱敏（手机号/地址/身份证）；审计保留原文但加密 |
| C4 | **密钥与依赖安全** | API key 泄露；第三方包漏洞 | M1 前 | `.env` 不进 git；启动时校验必需变量；`pip-audit` 进 CI |

## D. 可靠性与运维（4 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| D1 | **迁移回滚策略** | 迁移写错会锁表/丢数据 | M1 前 | 每个迁移写 downgrade；上线前先在副本跑；禁止在业务高峰迁移 |
| D2 | **备份与恢复** | 演示前误删数据是常见事故 | M5 前 | 每日 `pg_dump` 到卷；恢复脚本演练一次；Redis 只做缓存不备份 |
| D3 | **配置与环境差异** | dev/prod 配置混用会出事故 | M1 前 | `.env.dev/.env.prod`；配置启动时校验；敏感值只从环境变量读 |
| D4 | **容量与成本上限** | 模型 API 按 token 计费，演示跑飞会烧钱 | M3 前 | 每租户日 token 上限；单会话最大轮数；超限降级到话术 |

## E. 质量与测试（3 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| E1 | **测试分层没定**：单测/集成/契约/E2E/chaos 各测什么？ | 没有分层会导致“全靠手点” | M1 前 | 单测（纯函数/状态机）→ 集成（服务+DB）→ 契约（OpenAPI/proto）→ E2E（一条退款链路）→ chaos（3 个故障场景） |
| E2 | **SSE 并发怎么压测** | 普通 HTTP 压测工具测不了长连接 | M6 前 | k6 用 `http.batch` + 长读；或自写 asyncio 脚本维持 100 连接；指标看连接数/断线率/首 token |
| E3 | **LLM 非确定性怎么回归** | 同一 prompt 结果会变，直接断言会 flaky | M3 前 | 断言“工具调用序列 + 关键词 + 引用来源”，不断言全文；关键链路用录制回放（P2 能力） |

## F. 项目执行（3 个）

| # | 问题 | 为什么重要 | 什么时候必须定 | 建议 |
|---|---|---|---|---|
| F1 | **时间估算没有依据**：8 周是拍的 | 单人项目最容易低估联调 | 立即 | 每个里程碑留 30% buffer；第 1 周结束做一次“实际 vs 计划”校准 |
| F2 | **P2 接口冻结时间**没定 | P1 依赖 P2 的 Runtime，接口一变 P1 返工 | M1 前 | 第 1 周末冻结 5 个抽象接口；之后只加不改 |
| F3 | **简历 bullet 什么时候写** | 等做完再写会忘细节 | 立即 | 现在就用占位符写 4 条 bullet，每周更新数字 |

## G. 还有三个容易被忽略的（补充）

| # | 问题 | 建议 |
|---|---|---|
| G1 | **指标基数爆炸**：`tenant_id` 做 Prometheus label 会炸 | tenant_id 只进日志/trace，不进指标 label；指标用 `plan`、`route` 维度 |
| G2 | **流式取消**：用户点“停止”后，模型调用还在跑 | SSE 断开 → 取消 asyncio task → 记录 `cancelled` 指标；超时兜底 |
| G3 | **演示故障注入开关**：演示时怎么“优雅地让 order 挂掉” | `order-service` 提供 `/admin/chaos?mode=timeout`，仅 admin 可调；演示脚本预置 |

---

# 第八部分 · 待决策清单（按优先级）

| 优先级 | 决策 | 截止 |
|---|---|---|
| P0 | 前端形态（原生 JS vs React） | M1 前 |
| P0 | 测试分层与 CI 流水线 | M1 前 |
| P0 | P2 接口冻结 | 第 1 周末 |
| P1 | 幂等键规则与冲突返回 | M4 前 |
| P1 | 转人工交接协议 | M4 前 |
| P1 | 知识库更新/删除策略 | M3 前 |
| P1 | JWT 撤销与 refresh 轮换 | M2 前 |
| P2 | 文件上传与存储 | M4 前 |
| P2 | 对账与不一致修复 | M5 前 |
| P2 | 备份恢复演练 | M5 前 |
| P3 | 多语言、OCR、推荐 | 不做 |

---

# 附录 · 分册索引

- `docs/PROJECT_PLAN.md`：原始项目计划（边界、选型、SLO、风险）
- `docs/SERVICE_DECOMPOSITION.md`：拆分原则、服务职责、数据边界、实施顺序
- `docs/COMMUNICATION.md`：15 条链路的协议/超时/重试/幂等
- `docs/adr/0002-grpc-for-knowledge.md`：gRPC 范围与止损线
- `docs/design.md`：早期架构草案
- `db/schema.sql`：表结构
- `proto/knowledge.proto`：gRPC 契约
