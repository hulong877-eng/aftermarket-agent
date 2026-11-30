> **已废弃**：微服务版本的设计裁决，当前架构见 ADR-0006。

# 设计裁决记录（v1.1）

> 对应 `DESIGN_REVIEW.md` 的 7 处矛盾、13 处未定义、4 处风险。
> 每条都给**最终裁决**，不再保留“待定”。自本文起，`SYSTEM_DESIGN.md` 与 `FINAL_DESIGN.md` 按此执行。

## 一、7 处矛盾（已裁决）

| # | 裁决 |
|---|---|
| 1 服务口径 | 统一为 **6 个业务服务 + 1 个 worker**：gateway / chat / agent / ticket / order / knowledge + worker；基础设施 3 个（PG / Redis / Chroma） |
| 2 ANSWERING 状态 | **取消**。回答是一次 turn 内的过程，不持久化；持久态只有 8 个：IDLE/COLLECTING/CONFIRMING/EXECUTING/WAIT_APPROVAL/DONE/HANDOFF/HUMAN |
| 3 续传游标 | 用 `messages.id`（bigserial）作为 `seq`；`after={seq}`；`message_id`（uuid）只做幂等与前端展示；SSE 的 `id:` 也用 seq |
| 4 状态归属 | `conversation_states` **归 agent**；chat 通过 agent 内部接口读状态用于展示/路由，不直接写 |
| 5 审计归属 | 拆两张：`auth_audit` 归 **gateway**（登录/刷新/越权）；`business_audit` 归 **ticket**（工单/审批）。禁止跨服务写 |
| 6 对账方式 | `refunds` 归 order；ticket 的每日任务调用 **order 内部对账 API**（分页）比对，不跨库读 |
| 7 可退金额 | `orders.refunded_total` 由 order 在退款成功事务内累加；`remaining = amount - refunded_total` |

## 二、13 处未定义（已裁决）

| # | 缺口 | 裁决 |
|---|---|---|
| 8 | 租户级配置 | 新增 `tenant_settings`（审批阈值、月配额、日 token 上限、模型名、知识库开关）；Redis 缓存 60s；缺省值兜底 |
| 9 | 分类与对话调用 | **保留两次模型调用**（可观测、可单独降级）；分类限 200 tokens、温度 0；M6 再评估合并 |
| 10 | 模型并发 | 进程内 `asyncio.Semaphore(8)` + 等待队列上限 50；429 指数退避；排队超限返回“繁忙”并转人工 |
| 11 | Chroma 隔离 | 单 collection + `tenant_id` metadata，检索层强制过滤；租户 > 50 再考虑按租户分 collection |
| 12 | PG/Chroma 双写 | 先写 PG（`status=PENDING`）→ 写向量（id 用 chunk id，幂等）→ 置 `READY`；失败重试 3 次；每日扫描 `PENDING>10min` 补偿；检索只认 `READY` |
| 13 | Ingest job 归属 | knowledge 内部 worker（同镜像 `python -m knowledge.worker`）；`ingest_jobs` 表跟踪状态；`job_id` 即行 id |
| 14 | 通知 | 6 类事件（见 §21）；`notifications` 表 + mock 发送器；失败重试 3 次进死信；模板用代码常量 |
| 15 | hooks 失败语义 | `before_tool` 拒绝 → 回填 `ToolMessage(denied:原因)`；`after_tool` 异常 → `FactCard(unavailable)`；`before_reply` 拒绝 → 用 replacement；`on_handoff` 异常 → 固定兜底话术 + 建转人工任务 |
| 16 | 同会话并发 | `conversation_states.version` 乐观锁；冲突返回 409/40902 并带当前状态；前端刷新后重试 |
| 17 | 前端 token | access 存内存；refresh 走 HttpOnly Cookie（`SameSite=Strict`, `Path=/v1/auth`）；刷新单飞（共享 Promise）；401 只重试一次 |
| 18 | 部署细节 | migrate 用应用镜像跑 `alembic upgrade head` + `restart: on-failure`；TLS 用 openssl 脚本生成挂载；OTel Collector 作为 `obs` profile 可选；备份用宿主 cron `docker exec pg_dump` |
| 19 | SLO 口径 | 5 分钟窗口成功率；排除计划内重启；报告里写明测量方式与样本量 |
| 20 | SSE 与 HTTP/2 | SSE 走**独立 server 块并关闭 h2**（或独立端口），M1 用 `curl -N` 验证不缓冲 |
| 21 | 事件枚举 | 固定 6 类：`ticket.created`、`ticket.approved`、`refund.requested`、`refund.succeeded`、`refund.failed`、`notify.requested` |
| 22 | 可重试判定 | 网络/5xx/DEADLINE 可重试；4xx/参数/权限不重试；写操作仅在带幂等键时重试；最多 3 次带抖动 |

## 三、4 处风险（已处置）

| # | 风险 | 处置 |
|---|---|---|
| 23 | 100 SSE × 模型调用 | 压测用**录制回放**（不真打模型）；真实模型只做 10 并发验证；指标区分 `replay=true` |
| 24 | 单 PG 单点 | 接受；README 写明单点、备份策略与 RTO；未来加只读副本 |
| 25 | WSL loop 挂载失效 | `make docker-up` 自动检测并挂载；healthcheck 失败即提示；README 写清重启步骤 |
| 26 | 文档打架 | `SYSTEM_DESIGN.md` + `FINAL_DESIGN.md` 为唯一权威；其余冻结或归档（见文末） |

## 四、文档状态

| 文档 | 状态 |
|---|---|
| `SYSTEM_DESIGN.md` | **权威 · 概要设计** |
| `FINAL_DESIGN.md` | **权威 · 详细设计** |
| `RESOLUTIONS.md`（本文） | 裁决记录 |
| `DECISIONS.md` / `SERVICE_DECOMPOSITION.md` / `COMMUNICATION.md` / `AGENT_DESIGN.md` | 冻结（细节参考） |
| `DESIGN_REVIEW.md` | 历史（问题清单） |
| `PROJECT_PLAN.md` / `MASTER_PLAN.md` / `design.md` | **归档**（被 SYSTEM_DESIGN 取代） |
