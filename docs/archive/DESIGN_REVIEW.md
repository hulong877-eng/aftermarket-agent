# 设计自检报告（DESIGN REVIEW）

> 对象：`SYSTEM_DESIGN.md`、`FINAL_DESIGN.md`、`SERVICE_DECOMPOSITION.md`、`COMMUNICATION.md`、`DECISIONS.md`、`AGENT_DESIGN.md`、`PROJECT_PLAN.md`、`design.md`
> 方法：交叉比对 + 逐条检查“谁拥有数据、谁写、失败怎么办、怎么量化”
> 结论：**7 处自相矛盾（必须改）、13 处未定义（必须补）、4 处风险（需验证）**

---

# 一、自相矛盾（P0，不改会直接写错代码）

| # | 位置 | 矛盾点 | 影响 | 建议修法 |
|---|---|---|---|---|
| 1 | `design.md` / `PROJECT_PLAN.md` 写“5 个服务”；`SYSTEM_DESIGN.md` §12 写“7 个服务” | 服务口径不一致 | 拆分图、资源预算、简历描述都会对不上 | 统一为：**6 个业务服务 + 1 个 worker**（gateway/chat/agent/ticket/order/knowledge + worker）；基础设施 3 个（PG/Redis/Chroma） |
| 2 | `FINAL_DESIGN.md` §5 迁移表有 `ANSWERING`；§3 DDL 的 CHECK 列表没有 | 状态机与表约束冲突 | 写库直接报约束错误 | **取消 ANSWERING**：回答是一次 turn 内的临时态，不持久化；只保留 IDLE/COLLECTING/CONFIRMING/EXECUTING/WAIT_APPROVAL/DONE/HANDOFF/HUMAN |
| 3 | `SYSTEM_DESIGN.md` §7.3 说“消息 id 单调递增，按 after 补发”；`FINAL_DESIGN.md` §4.2 用 `message_id`（uuid）做 `after` | uuid 无序，无法做游标 | 断线重连会漏消息或重复 | 续传游标用 **`bigserial seq`**（`messages.id`），`message_id` 只做幂等/前端展示；`after={seq}` |
| 4 | `SYSTEM_DESIGN.md` §8.2 把 `conversation_states` 归 **chat**；但 `AGENT_DESIGN.md` §12 说 agent 的 hooks 写状态 | 跨服务写别人的表 | 破坏“一表一主”，也会产生并发写冲突 | 二选一：**(A) 状态归 agent**（chat 通过 agent 内部 API 读状态用于路由/展示）——推荐；**(B) 归 chat**，agent 只能调 chat 内部接口写 |
| 5 | `SYSTEM_DESIGN.md` §8.2 说 `audit_logs` 归 **ticket**；`PROJECT_PLAN.md` 说 gateway 是“审计入口” | 入口与属主不是同一个服务 | 要么 gateway 直写别人库，要么审计漏记 | **gateway 只产生审计事件**（写 outbox/Stream），由 ticket 统一落库；或 gateway 自建 `auth_audit`，ticket 只管业务审计（推荐后者，边界更清） |
| 6 | `FINAL_DESIGN.md` §15 说 ticket 的 `jobs.py` 做对账；但 `refunds` 归 **order** | 对账要跨库读 | 违反数据所有权，或只能直连库 | ticket 调 **order 的内部对账 API**（分页拉取），或 order 每日推送对账快照事件；**不直连库** |
| 7 | `db/schema.sql` 的 `orders` 没有 `refunded_total`；但文档反复说“剩余可退” | 无法算“剩余可退金额” | 退款金额算错，或每次全表聚合 | `orders` 加 `refunded_total numeric(12,2) default 0`，退款成功时在同一事务内累加；或明确用 `SUM(refunds)` 并接受性能 |

---

# 二、未定义（P1，设计缺口）

| # | 缺口 | 为什么必须定 | 建议 |
|---|---|---|---|
| 8 | **租户级配置没有载体**：审批阈值 200、配额、模型选择、知识库开关，全写在文档里 | 不同商家阈值不同；硬编码无法演示“配置生效” | 建 `tenant_settings` 表（jsonb 或列式），带默认值；审批阈值读配置 |
| 9 | **意图分类与主对话是否合并**：现在每轮至少 2 次模型调用 | 直接翻倍延迟与成本 | 先保留两次调用（可观测、可降级），M6 再评估合并或换小模型 |
| 10 | **模型并发控制**：100 SSE 同时在线会同时打 DeepSeek | 供应商 429 会把演示打崩 | 进程内信号量（默认并发 8）+ 队列 + 429 退避；指标暴露排队长度 |
| 11 | **Chroma 租户隔离方式**：collection per tenant 还是单 collection + filter | 影响扩容、清理、越权风险 | 单 collection + `tenant_id` metadata 过滤，检索层强制；collection per tenant 作为 >50 租户的演进 |
| 12 | **PG 与 Chroma 双写一致性**：chunk 写 PG、向量写 Chroma，无事务 | 一半成功会导致“检索不到/幽灵结果” | 先写 PG（status=PENDING）→ 写向量 → 成功置 READY；失败重试 + 每日补偿扫描；检索只认 READY |
| 13 | **Ingest 的 job 由谁执行**：gRPC Ingest 返回 job_id 后没下文 | 文档上传后永远不 ready | knowledge 内部独立 worker 命令（同镜像），`ingest_jobs` 表跟踪状态 |
| 14 | **通知设计**：worker 说发通知，但没有事件类型、模板、渠道、失败重试 | 演示时“审批通过”没有反馈 | 事件：`ticket.created/approved/rejected/refunded/refund_failed`；模板用代码常量；渠道 mock（写表 + 日志）；失败重试 3 次 |
| 15 | **hooks 的失败语义**：before_tool 拒绝、after_tool 抛错、before_reply 拒绝分别怎么处理 | 运行时行为不确定，容易写出“静默失败” | `before_tool` 拒绝 → 回填 `ToolMessage(error)` 让模型改口；`after_tool` 异常 → `FactCard(unavailable)`；`before_reply` 拒绝 → 用 replacement 兜底 |
| 16 | **同一会话并发**：两个标签页同时发消息 | 状态机被并发推进，可能重复建单 | `conversation_states` 加 `version`，乐观锁；冲突返回 409，前端重试 |
| 17 | **前端 token 存放与刷新**：access 存哪、refresh 怎么带、并发刷新怎么办 | 刷新风暴会把自己踢下线 | access 放内存；refresh 走 HttpOnly Cookie；刷新用单飞（Promise 去重），失败才跳登录 |
| 18 | **部署细节**：migrate job 用哪个镜像、失败是否重试；TLS 证书怎么生成；OTel Collector 是否部署；备份 cron 放哪 | M1 会卡在这些“非代码”问题上 | migrate 用独立镜像 + `restart: on-failure`；证书用 openssl 生成挂载；OTel Collector 作为可选 profile；备份用宿主 cron 调 `docker exec pg_dump` |
| 19 | **SLO 测量口径**：99% 可用性按什么窗口、是否剔除计划重启 | 没有口径就无法验收 | 演示期按 5 分钟窗口的成功率；计划内重启不计入；报告里写明 |
| 20 | **Nginx 下 SSE 与 HTTP/2 共存**：`http2 on` 对 SSE 的影响未验证 | 可能表现为“不流式/缓冲” | 单独 server 块给 SSE 关 h2（`listen 443; http2 off` 或独立端口），M1 验证 |
| 21 | **事件类型枚举**：outbox 里到底有哪些 event_type | 消费端无法穷举，测试难写 | 固定 6 类：`ticket.created/approved/refund.requested/refund.succeeded/refund.failed/notify.requested` |
| 22 | **错误重试的“可重试”判定**：哪些错误重试、哪些不重试 | 重试写操作会产生副作用 | 规则：网络/5xx/超时可重试；4xx/参数/权限不可重试；写操作只在有幂等键时重试 |

---

# 三、风险（P2，需要验证或接受）

| # | 风险 | 说明 | 应对 |
|---|---|---|---|
| 23 | 100 SSE × 每轮 2 次模型调用 | 成本与供应商限流双重压力 | 压测时用录制回放（不真打模型）；真打模型只做小规模（10 并发）验证 |
| 24 | 单 Postgres 是单点 | 演示期可接受，但面试会问 | README 明说：单点、备份策略、未来读写分离 |
| 25 | WSL Docker 的 loop 挂载重启失效 | 每次重启要手动挂载，演示前容易翻车 | `make docker-up` 里自动检测并挂载；README 写清 |
| 26 | 文档之间重叠（9 份） | 改一处忘另一处，容易再次矛盾 | 见下节“文档治理” |

---

# 四、文档治理（避免以后继续打架）

当前 9 份 md 有重叠。建议明确层级，其余标注状态：

| 文档 | 定位 | 状态 |
|---|---|---|
| `SYSTEM_DESIGN.md` | **概要设计，唯一权威** | 维护 |
| `FINAL_DESIGN.md` | 详细设计（接口/DDL/Prompt），跟随概要 | 维护 |
| `DECISIONS.md` | 22 项决策记录 | 冻结（作为决策依据） |
| `SERVICE_DECOMPOSITION.md` | 拆分细节 | 冻结 |
| `COMMUNICATION.md` | 通信细节 | 冻结 |
| `AGENT_DESIGN.md` | Agent 细节 | 冻结 |
| `PROJECT_PLAN.md` | 早期计划 | **归档**（被 SYSTEM_DESIGN 取代） |
| `design.md` | 早期草案 | **删除或归档** |
| `MASTER_PLAN.md` | 合并版 | **归档**（与 SYSTEM_DESIGN 重复） |

**规则**：改设计只改 `SYSTEM_DESIGN.md` + `FINAL_DESIGN.md`；冻结文档只读；每份冻结文档头部加一句“已被 SYSTEM_DESIGN 取代”。

---

# 五、修复顺序（建议）

1. **先修 7 处矛盾**（半天）：服务口径、状态枚举、续传游标、状态归属、审计归属、对账方式、可退金额
2. **再补 6 个关键缺口**（1 天）：租户配置、模型并发、Chroma 隔离、双写一致性、Ingest job、hooks 失败语义
3. 其余（并发控制、前端 token、部署细节、SLO 口径）在 M1/M2 前补齐
4. 文档治理：把 `design.md` / `PROJECT_PLAN.md` / `MASTER_PLAN.md` 标为归档
