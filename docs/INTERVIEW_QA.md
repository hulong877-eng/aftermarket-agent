# P1 面试问答（基于现状，不吹）

> 用法：面试前读一遍，确保每个答案都能落到代码/数字上。答不上来的，就是还要补的。

## 0. 30 秒介绍

> 一个多租户售后 Agent 服务端：6 个服务 + worker，Docker Compose 单机部署。
> Agent 只做理解与表达，金额、状态、审批、工具参数由代码裁决。
> 退款用三层幂等保证不重复，跨服务用 outbox + 补偿，下游故障时降级转人工。
> 实测 1000 并发重复请求只产生 1 单 1 退款，100 并发 SSE 的 P95 是 1.5 秒。

## 1. 为什么拆 6 个服务？为什么不是单体？

**答**：拆的依据是四条——数据所有权、伸缩特征、故障域、变更频率。

- 数据：订单、工单、会话、知识库各归各的
- 伸缩：chat 吃连接数，knowledge 吃 CPU，order 是 IO
- 故障：知识库挂了不能拖垮建单
- 变更：prompt/工具改得勤，不能重启 SSE

**如果重做**：会先做模块化单体（一个进程、按目录分模块），有真实流量和团队后再拆。单人是分布式调试成本最高的场景，我先拆是因为要练这个能力，不是因为当时必须。

> 不要说“微服务更先进”。要说“我为了练拆分而拆，并知道代价”。

## 2. outbox 到 Redis Streams，怎么保证不丢不重？

**答**：

- 业务事务内写 `outbox`（和工单同一事务）
- 投递器 `FOR UPDATE SKIP LOCKED` 取未发布事件，`XADD` 后标记 `published_at`
- 消费端 `consumed_events` 唯一键去重，成功才 `XACK`
- 失败：attempts 计数，重新入队最多 3 次，超限进 `stream:dead`
- 对账兜底：退款成功但工单没回写，每日对账自动修复

**边界（主动说）**：除了失败重投 + 死信，worker 每 30 秒用 `XAUTOCLAIM`（min-idle 60s）回收 pending，所以消费者崩溃留下的 PEL 会被重新处理；处理逻辑本身幂等，重复投递安全。

## 3. 1000 并发怎么证明“不是恰好没撞上”？

**答**：

- 同一个 `Idempotency-Key`，25 并发，1000 次请求
- 断言：`distinct ticket_id == 1`、`refunds` 行数 == 1、HTTP 全 201
- 兜底不是脚本，是数据库唯一约束：`tickets(tenant_id, idem_key)`、`refunds(tenant_id, idem_key)`
- 另外用不同 key 再跑一次，确认不是“全被拒绝”

**不同 key 的竞态**：两个不同 `Idempotency-Key` 同时创建同一订单退款时，`tickets(tenant_id, idem_key)` 唯一约束挡住输家；代码用 `INSERT ... ON CONFLICT DO NOTHING` 回查已有单并返回 201，不抛 500。单测/集成用例：`tests/integration/test_ticket_biz_idem.py`。

**局限**：1000 并发仍是单机、同一 key 的回放；不同 key 的竞态只验证了“不 500、返回同一单”，没有做更高并发。

## 4. 多租户隔离，数据库层怎么兜底？

**答（现状）**：全表 `tenant_id`，查询显式带租户条件，跨租户返回 404；
资金链路（tickets/approvals/refunds/orders/shipments）由 Postgres RLS 兜底，ticket/order 以非 owner 角色连接，
无租户上下文返回 0 行，跨租户写入被数据库拒绝；`app_rw` 读不到 users 表。

**实际实现**：会话级 `set_config('app.tenant_id', :t, false)`，不是 `SET LOCAL`。原因是单请求内会多次 commit，`SET LOCAL` 在第一次 commit 后就失效。

代价与补救：

- 每次从连接池取出连接时（checkout）先覆盖 GUC（有租户写租户，没有写空）；
- `finally` 里再清一次；即使这次清理失败，下一次 checkout 也会覆盖；
- 所以正确性不依赖“业务代码记得清”，而是“每次取出连接先重置”。

**仍有的缺口**：conversations/messages/documents/chunks 还是应用层过滤。更彻底的做法是 pool checkout 事件里统一 `RESET app.tenant_id` + `FORCE ROW LEVEL SECURITY`，当前没做。

## 5. 两个副本同时处理同一个会话会怎样？

**答**：会话状态在 `conversation_states`，设计上带 `version` 乐观锁，但代码还没用；多副本时存在并发覆盖风险。

**怎么修**：状态更新改成 `UPDATE ... WHERE version = :v`，冲突返回 409，前端刷新重试；SSE 消息通过 Redis Pub/Sub 广播，避免只推给同一实例。

> 这题现在答不完整，补 RLS 时一起补，或者明确说“单机部署，暂未开启多副本”。

## 6. 下游 503 时用户看到什么？

**答**：Agent 调订单工具失败 → 工具返回错误事实卡 → 模型改口为“物流查询暂时失败，需要我登记工单吗” → 不抛 5xx。故障注入脚本实测：HTTP 201 + 降级话术，恢复后订单接口 200。

## 7. 可观测做到什么程度？

**答**：

- Prometheus 抓 6 个服务，Grafana 6 面板（QPS/P95/5xx/工具/意图/转人工）
- 6 条告警规则（5xx 比例、5xx 错误数、P95、转人工、队列积压、退款失败率）
- OTel → Jaeger，chat→agent 一次 14 spans
- 日志 JSON 带 `trace_id`，响应头 `X-Trace-Id`

**缺口**：gRPC 那一跳没埋点；告警没有接 Alertmanager/值班。

## 8. 这个业务有什么价值？

**答（直接承认）**：产品上它就是店小蜜的简化版，没有差异化。我选它是因为售后同时有资金、状态、跨服务一致性三个硬问题，适合练 Agent 后端的工程能力。它的价值是参考实现和可验证的工程数据，不是商业创新。

> 不要硬吹“更智能”。承认产品普通，把话题拉回工程。

## 9. 你最大的坑是什么？

**答**：并发写审计日志导致哈希链断裂——Agent 并行调工具，两个线程读到同一个 `prev`，写了两条 `GENESIS`。修法是 `append` 加锁，把“读 prev → 算 hash → 写盘 → 更新 prev”变成原子操作。

第二个坑：Docker 守护进程重启后内嵌 DNS 失效，容器把 `redis` 解析成 `127.0.0.1`，注册全 500；处理是重建 compose 网络。

## 10. 如果只能保留一个设计，你保留哪个？

**答**：Agent 的“薄”边界——金额、状态、审批、工具参数全部由代码裁决。它决定了系统可审计、可测试，也决定了模型换掉不影响正确性。

## 11. 你用了哪些技术，各自为什么？

| 选择 | 理由 | 放弃了什么 |
|---|---|---|
| FastAPI | 异步、SSE、OpenAPI | Go 的性能 |
| Postgres | 事务、唯一约束、RLS 可讲 | 分库的扩展性 |
| Redis Streams | 已有 Redis，consumer group 够用 | Kafka 的吞吐与保留 |
| gRPC（仅检索） | 高频、强类型、deadline | 全 HTTP 的简单 |
| Compose | 单机可复现 | K8s 的调度与自愈 |
| Chroma | 独立容器、易替换 | pgvector 的运维简单 |

## 12. 自测清单（答不上就补）

1. 三层幂等分别防什么？
2. outbox 为什么不能直接发消息？
3. 消费重复怎么去重？
4. 金额为什么不能由模型算？
5. 状态机为什么不在 prompt 里？
6. 租户隔离漏了 where 会怎样？
7. 两个副本同会话会怎样？
8. 下游 503 用户看到什么？
9. 首 token 慢怎么定位？
10. 1000 并发脚本的局限是什么？
