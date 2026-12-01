# P1 决策清单（22 项缺口的具体方案）

> 对应 `MASTER_PLAN.md` 第七部分。每项：决策 → 理由 → 实现要点 → 验收 → 工作量。
> 优先级：**P0 立刻做 / P1 MVP 内 / P2 演示后 / P3 不做**。

## 0. 总览与裁剪

| # | 事项 | 优先级 | 工作量 | 决策一句话 |
|---|---|---|---|---|
| A1 | 前端形态 | **P0** | 3d | 原生 JS + 本地打包的 marked/DOMPurify，无构建 |
| A2 | 转人工交接 | **P0** | 2d | `mode=bot/human` + 交接摘要 API + 同一 SSE 回写 |
| A3 | 上传凭证 | P2 | 2d | MinIO 预签名上传，5MB/3 张，去 EXIF |
| A4 | 多语言 | **P3** | 0 | 只做中文，字段预留 `lang` |
| B1 | 知识库更新/删除 | **P1** | 2d | 版本化 + active 标记 + 灰度切换 |
| B2 | 数据保留/删除 | P2 | 1d | 90/365 天保留 + 软删 30 天冷静期 |
| B3 | 对账与修复 | **P1** | 2d | 每日对账 job，三类差异分别处理 |
| B4 | 幂等键冲突 | **P0** | 0.5d | 同键同 hash 复用，同键异 hash 返回 409 |
| C1 | JWT 撤销/轮换 | **P0** | 2d | refresh 存 Redis + jti + 重用检测 |
| C2 | XSS/CSRF/SSRF | **P0** | 1d | DOMPurify + CSP；JWT 走 Header；工具禁 URL |
| C3 | PII 脱敏 | P1 | 1d | 日志中间件正则脱敏，审计加密 |
| C4 | 密钥/依赖安全 | **P0** | 0.5d | 启动校验 + pip-audit |
| D1 | 迁移回滚 | **P0** | 0.5d | 每个 revision 写 downgrade，expand/contract |
| D2 | 备份恢复 | P2 | 1d | 每日 pg_dump，季度演练 |
| D3 | 配置隔离 | **P0** | 0.5d | pydantic-settings + .env.dev/.prod |
| D4 | 成本上限 | **P1** | 1d | 租户日 token 上限 + 会话轮数上限 |
| E1 | 测试分层 | **P0** | 2d | 单测/集成/契约/E2E/chaos 五层 |
| E2 | SSE 压测 | P1 | 2d | 自写 asyncio 压测（k6 不擅长长连接） |
| E3 | LLM 回归 | **P1** | 1d | 断工具序列/关键词/引用，不断全文 |
| F1 | 时间估算 | **P0** | 0.5d | 三点估算 + 30% buffer + 每周校准 |
| F2 | P2 接口冻结 | **P0** | 0.5d | 第 1 周末冻结 5 个抽象 |
| F3 | 简历 bullet | **P0** | 0.5d | 现在写占位符，每周填数 |
| G1 | 指标基数 | **P1** | 0.5d | 禁 tenant_id 做 label |
| G2 | 流式取消 | **P1** | 1d | 断开即 cancel，记录 cancelled |
| G3 | 故障注入 | **P1** | 0.5d | `/admin/chaos` 开关，仅 admin |

**P0 合计约 13 天**（含在 8 周内）；P1 约 9 天（可延到 M5–M6）；P2 约 4 天（演示后）；P3 砍掉。

---

## A. 产品与体验

### A1 前端形态（P0，3d）

**决策**：原生 JS（ES module，无构建工具）+ 本地打包的 `marked.min.js` 与 `DOMPurify`，由 Nginx 直接托管静态文件；工单后台用同一个静态站里的表格页。

**理由**：React 会引入 node 工具链与构建步骤，单人项目里 70% 的前端时间花在工程配置上；而你需要的是"能演示、能断线重连、不 XSS"。

**实现**
- 目录：`web/index.html`、`web/chat.js`、`web/admin.html`、`web/vendor/`（提交 marked/dompurify）
- 消息发送：`POST /v1/chat/messages` → 返回 `message_id` 与 `stream_url`
- 接收流：`GET /v1/chat/stream/{conv}?after={message_id}`，服务端按 `after` 补发并续接；前端用 `fetch + ReadableStream`（不用 EventSource，因为要带 Authorization 头），**断线时用 `after` 重连**
- 渲染：`DOMPurify.sanitize(marked.parse(text))`，代码块不做高亮
- 断线重连：指数退避 3 次；重连后按 `after` 去重（消息 id 递增）

**验收**
- 拔网 5 秒再恢复 → 不重复、不丢消息
- 输入 `<img src=x onerror=alert(1)>` → 不执行
- 首屏加载无外网请求（CDN 已被墙，必须本地打包）

### A2 转人工交接（P0，2d）

**决策**：会话增加 `mode`（bot/human）与 `assigned_to`；Agent 通过工具 `request_handoff(reason, summary)` 触发；交接时生成结构化摘要给客服；客服回复走同一 SSE 通道。

**实现**
- 表：`conversations.mode`、`assigned_to`、`handoff_at`；`messages.sender_type` 增加 `agent`/`system`
- 交接摘要：`GET /v1/handoff/{conversation_id}` 返回
  ```json
  {"summary": "...", "last_messages": [...], "tool_results": [...], "ticket_id": "...", "reason": "..."}
  ```
  摘要由规则拼装（最近 10 条 + 工具结果 + 工单要点），**不额外调 LLM**（省钱且稳定）
- 客服回复：`POST /v1/chat/agent-reply`（role=agent）→ 写入 messages → 通过 SSE `event: agent_message` 推给用户
- 恢复机器人：`POST /v1/handoff/resume`（mode=bot）
- Agent 侧：`mode=human` 时 agent-service 直接拒绝生成，返回 409

**验收**
- 接管后 5 秒内 Agent 不再回复
- 客服消息 1 秒内到达用户
- 交接摘要包含工具调用结果与工单链接

### A3 上传凭证（P2，2d）

**决策**：MinIO（S3 兼容）预签名上传；限制 5MB、jpg/png/webp、每条消息最多 3 张；服务端校验 magic bytes 并剥离 EXIF。

**实现**
- `POST /v1/uploads/presign` → `{upload_url, object_key}`（TTL 5min，key 含 tenant）
- 客户端 PUT 到 MinIO → 再 `POST /v1/chat/messages` 带 `attachments[]`
- 校验：Pillow 打开验证真实格式、重编码（顺带剥 EXIF）、生成 256px 缩略图
- 读取：只允许同租户预签名 GET（30 分钟）

**验收**
- 改后缀的 `.exe` 被拒
- GPS EXIF 被清除
- 跨租户读图 403

### A4 多语言/语气（P3，0d）

**决策**：只做中文；`messages.lang` 字段预留；语气固定在 system prompt（简洁、不承诺、不臆测）；不接翻译。

---

## B. 数据与状态

### B1 知识库更新/删除（P1，2d）

**决策**：文档版本化 + chunk `active` 标记 + 灰度切换；删除软删 + 24h 硬删。

**实现**
- `documents` 增加 `version int`、`content_hash`、`status(PENDING/READY/ARCHIVED/DELETED)`
- `chunks` 增加 `doc_version`、`active bool`
- 更新流程：算 hash → 未变则跳过 → 新版本 INSERT（active=false）→ 切分入库 → 校验条数 → 事务内 `active` 翻转 → 旧版异步删除
- 检索条件必须带 `tenant_id + active=true`（knowledge service 层强制，漏了直接报错）
- 删除：`status=DELETED` 且 `active=false` → 定时任务 24h 后硬删

**验收**
- 更新文档后旧内容不再被检索
- 同一文档重复上传不产生重复 chunk

### B2 数据保留与删除（P2，1d）

**决策**：messages/conversations 保留 90 天，audit 365 天，trace 30 天；用户删除走软删 30 天冷静期。

**实现**
- 每日 03:00 retention job（worker 里）：按 `created_at` 批量删，每批 1000
- `DELETE /v1/me/data`：标记 `deleted_at`，检索与接口立即不可见；30 天后硬删
- 导出：`GET /v1/me/export` 返回 JSON（异步 job + 下载链接）

**验收**
- 过期数据被清、审计保留
- 删除后立刻搜不到

### B3 对账与不一致修复（P1，2d）

**决策**：每日 02:00 对账 job，三类差异分别处理。

| 差异类型 | 处理 |
|---|---|
| 退款成功、工单未回写 | 自动回写并记事件 |
| 工单 REFUNDED、无退款记录 | 告警 + 建人工工单，不改状态 |
| 金额不一致 | 告警 + 挂起，不自动修 |

**实现**
- 表 `reconciliation_issues(id, type, ref, detail, status, created_at)`
- 对账范围：昨日 `refunds.status=SUCCESS` 与 `tickets.status=REFUNDED`
- 自动修复必须幂等（按 refund idem_key）

**验收**
- 人为制造三类差异，job 分别自动修/告警/挂起

### B4 幂等键冲突策略（P0，0.5d）

**决策**：同 key 同参数 → 返回原响应（`Idempotent-Replayed: true`）；同 key 不同参数 → **409** 并返回原资源 id。

**实现**
- `idempotency_keys(tenant_id, key, endpoint, request_hash, response, status_code, created_at)`
- key 规则：`ticket:{tenant}:{order_no}:{type}`、`refund:{ticket_id}`
- `request_hash` = 规范化 JSON 的 sha256（排序 key、去空白）
- TTL 24h，定时清理

**验收**
- 重复提交返回同一条记录，不重复执行
- 同 key 改金额 → 409 + 原 ticket id

---

## C. 安全与合规

### C1 JWT 撤销与刷新轮换（P0，2d）

**决策**：access 15min（Authorization Header），refresh 7d（HttpOnly + SameSite=Strict Cookie）；refresh 存 Redis 带 `jti`；每次刷新轮换并做**重用检测**。

**实现**
- Redis：`rt:{jti}` → `{user_id, tenant, device, exp}`；`user_rt:{user_id}` 集合
- 刷新：旧 jti 必须存在 → 删旧、发新；若旧 jti 不存在（已被用过）→ **吊销该用户全部 refresh** 并告警
- 登出：删当前 jti；`GET/POST /v1/auth/sessions` 列出与撤销设备
- access 不建黑名单（15min 自然过期）；敏感操作（改密、审批）校验 `session_id` 仍在

**验收**
- 旧 refresh 重用 → 401 且该用户所有 refresh 失效
- 登出后 refresh 立即失效

### C2 XSS / CSRF / SSRF（P0，1d）

**决策**：前端只渲染 DOMPurify 白名单；JWT 走 Header（不做 Cookie 鉴权）→ CSRF 天然免疫；工具层禁止 URL 参数。

**实现**
- 后端返回纯文本 + 结构化 `citations`，不返回 HTML
- CSP：`default-src 'self'; script-src 'self'; object-src 'none'`
- refresh 走 Cookie 时加 `SameSite=Strict` + 自定义头校验（双保险）
- 工具白名单：本项目的工具全是内部服务，**不接受任意 URL**；未来若加 `fetch_url`，必须域名白名单 + 禁内网 IP + 3s 超时

**验收**
- 三个 XSS payload 均不执行
- 跨站表单提交被拒

### C3 PII 脱敏与日志（P1，1d）

**决策**：日志中间件统一脱敏；审计保存原文但字段级加密（Fernet），仅 admin 可解。

**实现**
- 正则：手机号 `1[3-9]\d{9}` → `138****8000`；身份证保留首尾；地址只留城市
- 订单号保留前 3 后 4
- 结构化日志字段级处理，禁止 `logger.info(payload)` 直接打 dict

**验收**
- 扫描 1 万行日志，无完整手机号/身份证
- 审计解密需要独立密钥

### C4 密钥与依赖安全（P0，0.5d）

**决策**：`.env` 不进仓库；启动时校验必填；CI 跑 `pip-audit`。

**实现**
- `Settings` 用 pydantic-settings，缺字段直接退出并打印缺哪个
- 禁止默认密钥（如 `SECRET_KEY=changeme` 时拒绝启动）
- `make audit`：`pip-audit -r requirements-core.txt`
- 镜像构建不 COPY `.env`（.dockerignore）

**验收**
- 删掉 `JWT_SECRET` 启动失败
- `pip-audit` 无 high

---

## D. 可靠性与运维

### D1 迁移回滚（P0，0.5d）

**决策**：每个 revision 必须写 `downgrade`；结构变更用 expand/contract 两阶段。

**实现**
- expand：加 nullable 列 → 回填 → 加约束；contract 在下个版本删旧列
- CI：空库 `upgrade head` → `downgrade base` → 再 `upgrade head`
- 禁止在迁移里做长事务/大表重写

**验收**
- 三步循环通过，数据不丢

### D2 备份与恢复（P2，1d）

**决策**：每日 `pg_dump -Fc` 到卷，保留 7 天；季度演练一次恢复。

**实现**
- `scripts/backup.sh`：dump + 校验大小 + 保留策略
- `scripts/restore.sh`：恢复到一个新库并跑行数校验
- Redis 只做缓存，不备份；Chroma 可从文档重建

**验收**
- 从备份恢复到新库，关键表行数一致

### D3 配置与环境（P0，0.5d）

**决策**：pydantic-settings + `.env.dev/.env.prod/.env.example`；启动校验；敏感项只从环境读。

**验收**
- dev/prod 混用能立即发现（比如 prod 缺 `REDIS_URL` 启动失败）

### D4 成本上限（P1，1d）

**决策**：租户日 token 上限 + 单会话最大轮数 20；超限降级话术并转人工。

**实现**
- Redis：`token:{tenant}:{yyyymmdd}` 计数，每次 LLM 调用后累加 `usage`
- 超限：直接返回固定话术 + 建"转人工"工单，不再调模型
- 记录 `usage_daily(tenant, date, tokens_in, tokens_out, calls)`

**验收**
- 把阈值调到 100 tokens，第二次提问即降级

---

## E. 质量与测试

### E1 测试分层（P0，2d）

| 层 | 测什么 | 工具 | 是否进 CI |
|---|---|---|---|
| 单测 | 状态机、幂等键、脱敏、预算裁剪 | pytest | ✅ |
| 集成 | 服务 + 真实 PG/Redis（compose profile） | pytest + httpx | ✅ |
| 契约 | OpenAPI schema、proto 兼容 | schemathesis/buf | ✅ |
| E2E | 一条完整退款链路（含审批） | pytest + httpx | ✅ |
| chaos | 3 个故障场景 | 脚本 | 手动/ nightly |

**验收**：`make test` 一键跑单测+集成；核心模块覆盖率 ≥70%，不追全局。

### E2 SSE 并发压测（P1，2d）

**决策**：自写 asyncio 压测脚本（k6 对长连接不友好），维持 N 条 SSE 并统计首 token、断线率。

**实现**
- `load/sse_load.py`：N 个协程，每 30s 发一条消息，读流；记录 TTFB、总时长、错误
- 场景：10/50/100 连接，各 120s
- 指标：连接成功率、首 token P95、断线率、服务端内存

**验收**：100 连接 120s，断线率 <1%，首 token P95 <2.5s

### E3 LLM 非确定性回归（P1，1d）

**决策**：断言"结构"而非"全文"；真实模型每周抽样，日常用录制回放。

**实现**
- 断言集合：工具调用集合、必含关键词、引用来源、禁止词、步数上限
- 每条用例跑 2 次，两次都过才算过
- 失败用例进 `quarantine`，不阻塞合并，但每周清理
- 复用 P2 的 record/replay 做确定性回归

**验收**：CI 跑 50 条用例，flaky 率 <5%

---

## F. 项目执行

### F1 时间估算（P0，0.5d）

**决策**：三点估算（乐观/最可能/悲观）+ 30% buffer + 每周五校准。

**实现**
- 每个里程碑列"编码 / 联调 / 调试 / 文档"四项
- 第 1 周结束做一次实际 vs 计划，偏差 >30% 就砍范围
- 记录在 `docs/ESTIMATE.md`，每周更新

### F2 P2 接口冻结（P0，0.5d）

**决策**：第 1 周末冻结 5 个抽象（`AgentRuntime`/`ToolRegistry`/`ContextManager`/`SessionStore`/`PermissionPolicy`），打 tag `v0.1.0`；之后只加不改，破坏性变更需 ADR + P1 同步。

**验收**：P2 有 changelog；P1 的 agent-service 只依赖这个 tag。

### F3 简历 bullet（P0，0.5d）

**决策**：现在就写 4 条占位符，每周填数字。

**模板**
- 自研售后 Agent 平台，支持 N 个租户、X 并发 SSE，P95 延迟 Y ms；
- 设计三层幂等（HTTP/工单/退款），重复退款 0 起，对账 job 自动修复 Z%；
- 用 outbox + 补偿替代分布式事务，支付超时场景自动转人工，失败率下降至 W%；
- 接入评测中台，回归用例 N 条，拦截 M 次 prompt 退化。

---

## G. 补充三项

### G1 指标基数（P1，0.5d）

**决策**：Prometheus label 只允许 `service/route_template/status/plan`；禁止 `tenant_id`、`session_id`、`order_no`。

**实现**：路由用模板（`/v1/orders/{id}` 而非真实 id）；高基数信息进日志与 trace；exemplar 带 trace_id。

**验收**：`/metrics` 序列数 <5000。

### G2 流式取消（P1，1d）

**决策**：客户端断开 → chat 检测 → 取消 agent 的 asyncio task → 关闭上游模型流 → 记 `cancelled` 指标。

**实现**
- SSE 端点循环里 `await request.is_disconnected()`
- agent 调用用 `asyncio.create_task` + `try/finally` 取消
- httpx stream 关闭；工具调用带超时并 cancel

**验收**：点停止后 1s 内上游无新增 token（日志可见），指标计数 +1。

### G3 故障注入（P1，0.5d）

**决策**：order-service 提供 `/admin/chaos?mode=timeout|error|slow&duration=30`，仅 admin token 可用，默认关闭。

**实现**
- 模式：`timeout`（睡 10s）、`error`（500）、`slow`（+2s）
- 只影响标记的租户/会话（避免演示时误伤）
- 指标打 `chaos=true` 标签，便于区分

**验收**：打开后 agent 降级转人工，关闭后 30s 内恢复。
