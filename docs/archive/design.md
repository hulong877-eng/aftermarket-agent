> ⚠️ **已归档**：早期草案，已被 SYSTEM_DESIGN.md 取代。请以 `SYSTEM_DESIGN.md`（概要）+ `FINAL_DESIGN.md`（细化）为准。

# 电商售后 Agent 平台 — 架构设计（P1）

> 目标：用 5 个服务展示「微服务 / 容器 / 数据库 / 服务通信 / 异步任务 / 多租户 / 幂等 / 审批 / 降级」，
> 同时 Agent 层保持"薄"——它只做意图理解、工具编排和话术，业务一致性全部由后端服务保证。

## 1. 为什么这个业务能撑起后端

售后天然包含四类"非 CRUD"问题，这正是面试官想听的：

| 问题 | 在售后里的具体形态 | 你要展示的技术 |
|---|---|---|
| 有状态流程 | 退款单：申请→审核→执行→完成/失败 | 状态机 + 事件表 |
| 资金安全 | 同一笔退款不能退两次 | 幂等键 + 唯一索引 + 唯一执行记录 |
| 权限与合规 | 大额退款要主管批 | 审批流 + RBAC + 审计 |
| 部分失败 | 退款调用支付超时 | saga 补偿 + 重试 + 转人工 |

## 2. 服务拆分（5 个服务 + 3 个基础设施）

```
                        ┌──────────────┐
  浏览器/小程序 ──────▶ │  gateway     │  JWT 鉴权 / 租户解析 / 限流 / 请求日志
                        └──────┬───────┘
                               │ HTTP
                 ┌─────────────┴──────────────┐
                 ▼                            ▼
        ┌────────────────┐          ┌──────────────────┐
        │  chat-service  │          │  ticket-service  │
        │ 会话/消息/SSE   │          │ 工单状态机/审批/  │
        │ 调 agent 流式   │          │ 幂等/审计/超时扫描 │
        └───────┬────────┘          └────────┬─────────┘
                │ HTTP(SSE)                  │ Redis Stream（异步事件）
                ▼                            ▼
        ┌────────────────┐          ┌──────────────────┐
        │  agent-service │          │  worker（同镜像） │
        │ P2 运行时 + 5 工具│        │ 退款执行/通知/对账 │
        └───┬────────┬───┘          └──────────────────┘
            │        │
            ▼        ▼
   ┌────────────┐  ┌──────────────┐
   │ knowledge  │  │ order-service│
   │ 文档/切分/  │  │ 订单/物流/支付│（mock 外部 OMS/WMS/Pay）
   │ 向量检索    │  │ 供 agent 调工具│
   └─────┬──────┘  └──────┬───────┘
         │                │
      Chroma           Postgres
```

| 服务 | 职责 | 必须展示的非 CRUD 能力 |
|---|---|---|
| `gateway` | 统一入口、鉴权、租户路由、限流 | 令牌桶限流、租户级配额 |
| `chat-service` | 会话、消息、SSE 流式转发 | 会话恢复、断流重连 |
| `agent-service` | 复用 P2 运行时，5 个工具 | 工具超时/降级、trace 上报 |
| `ticket-service` | 工单状态机、审批、幂等、审计 | 状态机、幂等键、审批阈值 |
| `order-service` | 订单/物流/支付 mock | 超时模拟、故障注入（供降级演示） |
| `knowledge-service` | 文档入库、切分、向量检索 | 异步解析、增量重建 |
| `worker` | 退款执行、通知、超时升级 | 事件消费、至少一次 + 幂等 |

基础设施：Postgres（业务库）、Redis（会话/限流/Stream）、Chroma（向量库，可嵌在 knowledge-service 内）。

## 3. Agent 只做四件事（保持"薄"）

1. **意图识别**：咨询 / 查单 / 申请售后 / 投诉 / 转人工
2. **工具编排**：调 `search_policy`、`get_order`、`get_shipment`、`create_ticket`、`request_refund`
3. **话术与引用**：政策回答必须带来源；金额规则必须复述
4. **拒答与转人工**：工具失败 / 无政策依据 / 用户情绪激烈 → 转人工

**不做**：不直接改订单状态、不自己算退款金额、不自己判断审批——这些全部调服务接口。

## 4. 工具清单（agent-service 暴露给模型）

| 工具 | 背后服务 | 关键约束 |
|---|---|---|
| `search_policy(query)` | knowledge-service | 返回带 source 的片段；空结果必须说"没有依据" |
| `get_order(order_no)` | order-service | 只能查本租户订单 |
| `get_shipment(order_no)` | order-service | 同上 |
| `create_ticket(type, order_no, reason, amount)` | ticket-service | 幂等键 = 会话 + 订单 + 类型 |
| `request_refund(ticket_id)` | ticket-service | 金额 > 阈值进入审批；执行幂等 |

## 5. 三条关键链路（面试要能画出来）

### 链路 A：政策咨询（同步）
```
用户 → gateway → chat → agent → search_policy → knowledge
                                      ↓
                              回答 + 来源文件名
```

### 链路 B：小额退款（自动，含幂等）
```
create_ticket(amount=150) → ticket 状态 PENDING → 规则引擎判"自动通过"
   → 发布事件 refund.requested → worker 消费 → request_refund(idem_key)
   → 支付成功 → REFUNDED；重复请求命中 idem_key，直接返回原结果
```

### 链路 C：大额退款（审批 + 补偿）
```
create_ticket(amount=800) → WAIT_APPROVAL → 主管审批（审批表 + 审计）
   → 通过 → 发布事件 → worker 执行 → 支付超时
   → 重试 2 次 → 仍失败 → 状态 REFUND_FAILED → 自动建"转人工"任务
```

## 6. 多租户与权限（必答题）

- 所有业务表带 `tenant_id`，仓储层强制注入过滤条件（不依赖开发者自觉）
- JWT 里带 `tenant_id` + `role`；gateway 校验后透传给下游
- 角色：`customer` / `agent`（客服）/ `supervisor`（可批大额）/ `admin`
- 跨租户访问一律 403，并写审计

## 7. API 契约（最小集）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/v1/chat/stream` | SSE；body: conversation_id + message |
| GET | `/v1/chat/{conversation_id}/messages` | 会话恢复 |
| POST | `/v1/tickets` | 创建工单（需 Idempotency-Key 头） |
| GET | `/v1/tickets/{id}` | 工单详情 + 事件时间线 |
| POST | `/v1/tickets/{id}/approve` | 审批（supervisor） |
| POST | `/v1/tickets/{id}/refund` | 触发退款（内部调用/worker） |
| GET | `/v1/orders/{order_no}` | 订单（内部） |
| GET | `/v1/shipments/{order_no}` | 物流（内部） |
| POST | `/v1/knowledge/search` | 检索（内部） |
| GET | `/healthz` `/metrics` | 健康与指标 |

## 8. 3 分钟演示脚本

1. 租户 A 问"七天无理由怎么算" → 带来源回答
2. 查物流 → 调两个工具，回答"已签收"
3. 申请 150 元退款 → 自动通过 → 状态 REFUNDED
4. **重复点一次** → 命中幂等，提示"已处理"，只退一笔
5. 申请 800 元退款 → WAIT_APPROVAL → 切 supervisor 批准 → 执行成功
6. 关掉 order-service → 再查物流 → agent 降级："查询服务暂不可用，已转人工"
7. 打开评测面板：本轮 trace、工具调用、token、失败分类

## 9. 8 周计划

| 周 | 交付 |
|---|---|
| 1 | compose 骨架 + gateway（JWT/租户/限流）+ DB migration |
| 2 | order-service mock（含故障注入）+ knowledge-service 入库/检索 |
| 3 | agent-service 接 P2 运行时 + 2 个工具 + SSE |
| 4 | ticket-service 状态机 + 幂等 + 审批表 |
| 5 | worker + Redis Stream + 退款执行 + 补偿 |
| 6 | 最小聊天页 + 工单后台（能用即可，别做设计） |
| 7 | 审计/指标/trace 接 P3 + 故障演练记录 |
| 8 | 收口：README、架构图、演示数据、简历 bullet |

## 10. 明确不做（防膨胀）

- 不做真实支付/物流对接，全部 mock 但要能注入超时与失败
- 不做复杂前端，聊天气泡 + 工单列表足够
- 不追求分布式事务，用「outbox + 幂等 + 补偿」讲清楚即可
- 不做推荐、营销、优惠券等与售后无关的模块
