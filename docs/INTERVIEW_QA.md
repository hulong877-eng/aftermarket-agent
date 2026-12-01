# 面试问答（当前单进程版本）

> 用法：面试前读一遍，确保每个答案都能落到代码/验收上。

## 0. 30 秒介绍

> 一个多租户售后 Agent 平台：单进程 FastAPI 挂 core 与 chat/agent/ticket/order/knowledge 六个模块，worker 旁挂，单机 Compose 部署。
> Agent 只做理解与表达，金额、状态、审批、工具参数由代码裁决。
> 请求路径用 `app_rw` + FORCE RLS，系统任务用 owner；退款有三层幂等和 outbox，异步 chat 有 job 表、原子抢单和 reaper。

## 1. 为什么从微服务退回单体？

**答**：拆分依据错了。原方案按技术分层拆，`conversations` 归 chat、`conversation_states` 归 agent，导致同一业务会话被拆到两个服务；单机多服务 + worker + 监控，常驻容器到十几个，跨服务一致性、内部 token、DNS/端口、镜像构建都要付出成本，而且必须起整栈才能验证。

单人开发下，分布式调试成本高于收益。现在保留模块边界，把调用改成进程内 service 函数，把事务收回本地；这不是“放弃架构”，是不再为不存在的组织规模付分布式税。

## 2. 现在这个形态还算“有边界”吗？

**答**：算，但边界靠代码约束而不是网络：

- 模块间只允许 import `services.<module>.service`，禁止直接 import 对方 store；`tests/boundaries/test_no_internal_http.py` 会扫描并失败。
- 表所有权明确：tickets/ticket_events/approvals 归 ticket，orders/shipments/refunds 归 order，conversations/messages 归 chat，documents/chunks 归 knowledge。
- 请求路径统一用 `tenant_session`（`app_rw` + `app.tenant_id`）；系统任务用 `system_session`（owner）。RLS 是最后一道防线。

## 3. RLS 怎么做的？

**答**：

- 两个引擎：owner 给迁移、seed、worker、reaper、publisher；`app_rw` 给 HTTP 请求路径。
- 5 张资金表 `ENABLE + FORCE ROW LEVEL SECURITY`；策略用 `app.tenant_id`，没有租户就写空，查询返回 0 行。
- owner 设 `BYPASSRLS`，只允许系统级跨租户操作；请求路径永远走 `app_rw`。
- 反向实验：把 `DATABASE_RW_URL` 临时指回 owner，`tests/integration/test_rls_engine.py` 第一条必须失败（租户 A 会看到全表）。这是“测试能失败”的证明，不是只验证应用层 where。

## 4. 幂等 / outbox / 状态机各自防什么？

**答**：

- **HTTP 幂等键**：同一请求重放返回原响应，防用户重复点击/客户端重试。
- **工单业务唯一键**：同一订单 + 同一类型只允许一张单，即使 HTTP key 不同；`ON CONFLICT` 回查已有单。
- **退款 idem_key**：同一退款只执行一次，防资金重复。
- **outbox**：业务事务内写事件，投递器 `FOR UPDATE SKIP LOCKED` 取未发布事件，避免“业务提交了但消息没发”。
- **消费去重**：`consumed_events` 唯一键 + 成功才 `XACK`，允许至少一次投递但副作用只一次。
- **状态机**：当前状态允许的动作白名单，模型输出不在白名单不执行；金额阈值走审批，不由模型裁决。

## 5. 并发和超时怎么处理？

**答**：

- 单进程内用 asyncio；工具按类型设超时，只读工具同轮用 `asyncio.gather` 并行，`create_ticket` 串行。
- 请求路径和系统任务各两个连接池：`pool_size=5 + max_overflow=5`，app 最多 20 条，worker 最多 20 条；Postgres `max_connections=200`。
- 会话状态用 `expected_version` 乐观锁：更新带 `WHERE version = :v`，冲突返回 409，调用方重试。
- LLM 有进程内并发/配额限制；模型慢不会无限占连接，聊天请求先落 job（异步模式）。

## 6. 可观测到什么程度？

**答**：

- app 与 worker 暴露 Prometheus 指标；Grafana 6 个面板：QPS、P95、5xx、工具调用、意图分布、转人工。
- 告警规则保留在 `deploy/grafana`；CI 不启动监控栈，本地 compose 启动。
- **没有 Jaeger**：当前没有 trace 后端，`OTEL_SDK_DISABLED=true`，指标保留。不要再说“全链路 trace”。

## 7. 这个项目最大的坑是什么？

**答**：两个真实的：

1. **RLS 静默失效**：合单进程后 app 统一用 owner 连接，owner 绕过 RLS；`scripts/rls_check.py` 自己开 `app_rw` 探针仍然 PASS，但 HTTP 路径已经不受保护。后来拆 owner/app_rw 双引擎，并加“把 RW URL 指回 owner 必须失败”的引擎级测试，才把假绿挡住。
2. **worker 镜像缺文件**：早期多阶段 COPY 只拷了服务自己的 package，worker 启动时 import 不到 services，表现为运行期才炸；后来单镜像直接拷全部 `services/ worker/`。

另一个坑是 Docker 守护进程重启后容器 DNS 失效，`redis` 被解析成 `127.0.0.1`，注册全 500；处理是重建 compose 网络。

## 8. 这个业务有什么价值？

**答**：产品上是店小蜜的简化版，没有商业创新。选它是因为售后同时有资金、状态、租户隔离三个硬问题，适合练 Agent 后端的工程能力。价值是参考实现和可验证数据，不是“更智能”。

## 9. 如果只能保留一个设计，你保留哪个？

**答**：Agent 的“薄”边界——金额、状态、审批、工具参数全部由代码裁决。模型换掉不影响正确性，这是系统可审计、可测试的根本。

## 10. 技术选择

| 选择 | 理由 | 放弃了什么 |
|---|---|---|
| FastAPI | 异步、SSE、OpenAPI | Go 的性能 |
| Postgres | 事务、唯一约束、RLS | 分库扩展性 |
| Redis Streams | 已有 Redis，consumer group 够用 | Kafka 吞吐/保留 |
| 进程内 knowledge | 去远程 RPC、少一跳网络 | 独立扩容 knowledge |
| Compose | 单机可复现 | K8s 调度与自愈 |
| Chroma | 独立容器、易替换 | pgvector 的运维简单 |

## 11. 自测清单

1. 三层幂等分别防什么？
2. outbox 为什么不能直接发消息？
3. 消费重复怎么去重？
4. 金额为什么不能由模型算？
5. 状态机为什么不在 prompt 里？
6. 租户隔离漏了 where 会怎样？
7. 同会话并发写怎么处理？（当前单进程；乐观锁已实现）
8. 下游 503 用户看到什么？
9. 首 token 慢怎么定位？
10. 1000 并发脚本的局限是什么？
