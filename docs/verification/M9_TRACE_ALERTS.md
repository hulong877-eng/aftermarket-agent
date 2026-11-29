# M9 补齐：trace 关联 / 告警规则 / 模型网关韧性

日期：2026-11-29

## 一、trace 关联

| 项 | 实现 | 验证 |
|---|---|---|
| 响应头 | 中间件写 `X-Request-Id` 与 `X-Trace-Id` | `/v1/auth/login` 返回 `x-trace-id: 0cae1c88…` |
| 日志 | JSON 日志自动带 `trace_id`（取当前 OTel span） | 日志字段可见 |
| 跨服务 | OTel + httpx 自动注入 `traceparent` | Jaeger 里 chat→agent 同一 trace |

## 二、Grafana 告警规则（3 条）

| 规则 | 条件 | for |
|---|---|---|
| 5xx 比例过高 | `5xx/总请求 > 5%` | 5m |
| P95 延迟过高 | `histogram_quantile(0.95) > 1s` | 5m |
| 转人工激增 | `increase(agent_handoff_total[5m]) > 20` | 5m |

落地方式：`deploy/grafana/provisioning/alerting/rules.yml`，数据源 uid 固定为 `prometheus`。
验证：`GET /api/v1/provisioning/alert-rules` 返回 **3 条**。

## 三、模型网关韧性

| 能力 | 实现 |
|---|---|
| 重试 | 429/5xx/网络错误重试 3 次，指数退避（0.5s/1s/2s） |
| 备用模型 | `MODEL_FALLBACK` 环境变量，主模型重试耗尽后试一次 |
| 并发 | `LLM_MAX_CONCURRENCY=8` 信号量 + 20s 排队超时 |
| 会话成本上限 | `CONV_TOKEN_CAP=20000`，Redis 计数，超限转人工 |
| 用量指标 | `llm_tokens_total{direction}` |

验证：`tests/unit/test_budget.py` 两个用例通过（超限抛 `BudgetExceeded`、按会话隔离）。

## 四、仍然没做的：Postgres RLS

原因：RLS 要同时改**数据库角色**、**连接串**、**每条查询的会话变量**，是一次独立变更窗口，不适合在已经跑通的系统上顺手改。

可执行方案（下一批）：

1. 迁移 0007：创建非超级用户角色 `app_rw`，授予表/序列权限；对 `conversations/messages/tickets/orders/refunds` 启用 RLS
2. 策略：`USING (tenant_id = current_setting('app.tenant_id', true)::uuid)`
3. 服务连接串换成 `app_rw`；迁移仍用 owner 角色
4. 中间件从 JWT 或 `X-Tenant-Id`（内部）解析租户，写 contextvar；`get_session` 在每个事务开头 `SET LOCAL app.tenant_id`
5. 验收：跨租户查询返回 0 行；漏设 GUC 时查询应报错而不是全表返回

## 五、测试与回归

```
25 passed（新增 token 预算用例）
SMOKE PASS
FEATURE CHECK PASS（refresh/限流/对账/AUTO_FIXED）
CHAT FLOW PASS
```
