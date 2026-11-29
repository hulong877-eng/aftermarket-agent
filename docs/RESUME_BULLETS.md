# 简历 bullet（P1，数字均来自实测）

> 原则：每一条都能在仓库里找到对应实现或验收记录；没有实现的不写。

## 主 bullet（4 条，每条一行）

1. **多服务售后 Agent 平台**：Docker Compose 单机部署 6 服务 + worker（网关、会话、Agent、工单、订单、知识库），链路覆盖 HTTP / gRPC / Redis Streams。
2. **Agent 与业务解耦**：LLM 只做意图与表达，金额计算、状态迁移、审批权限、工具参数由代码裁决；三层幂等（HTTP Key → 工单唯一键 → 退款 idem_key）+ outbox + 消费去重 + 死信，1000 并发重复请求实测 1 单 1 退款。
3. **多租户与资金安全**：全表 `tenant_id` + 查询强制带租户条件；tickets/approvals/refunds/orders/shipments 启用 Postgres RLS，ticket/order 以非 owner 角色连接（无租户上下文返回 0 行、跨租户写入被拒）；JWT + refresh 轮换与重用吊销 + Argon2。
4. **可观测与交付**：Prometheus 抓 6 服务、Grafana 6 面板 + 6 条告警、OTel→Jaeger 跨服务 trace；GitHub Actions 覆盖 lint/单测/依赖审计/迁移/RLS/退款 E2E/smoke。

## 备选（按岗位替换）

- 投后端岗：把第 4 条换成“对账 job 自动修复退款成功但工单未回写的差异；order 503 故障注入下接口返回 201 + 降级话术”。
- 投 Agent 岗：把第 2 条展开成“意图分类 + 4 工具 + 引用校验 + 转人工；确定性优先，避免‘确认’被误分类为闲聊”。

## 不要写进简历的

| 不要写 | 原因 |
|---|---|
| XAUTOCLAIM | 用的是重投 + 死信 |
| 6 条告警 | 实际 3 条 |
| 14 容器 | 13 个常驻（migrate 是一次性任务） |
| 百万级/高并发 | 实测规模是 100 SSE、1000 重复请求 |

## 一句话版本

> 多服务售后 Agent：Agent 只做表达、代码裁决金额与状态；三层幂等 + outbox，1000 并发只退一笔；gRPC 检索 + SSE + Prometheus/Jaeger 全链路。
