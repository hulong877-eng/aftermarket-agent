# M9 补齐：trace 关联 / 告警规则 / 模型网关韧性

日期：2026-11-29

## 一、trace 关联

| 项 | 实现 | 验证 |
|---|---|---|
| 响应头 | 中间件写 `X-Request-Id` 与 `X-Trace-Id` | `/v1/auth/login` 返回 `x-trace-id: 0cae1c88…` |
| 日志 | JSON 日志自动带 `trace_id`（取当前 OTel span） | 日志字段可见 |
| 跨服务 | OTel + httpx 自动注入 `traceparent` | Jaeger 里 chat→agent 同一 trace |

## 二、Grafana 告警规则（6 条）

| 规则 | 条件 | for |
|---|---|---|
| 5xx 比例过高 | `5xx/总请求 > 5%` | 5m |
| 5xx 错误数 | `increase(5xx[5m]) > 5` | 5m |
| P95 延迟过高 | `histogram_quantile(0.95) > 1s` | 5m |
| 转人工激增 | `increase(agent_handoff_total[5m]) > 20` | 5m |
| 事件队列积压 | `stream_pending_messages > 100` | 5m |
| 退款失败率 | `failed / total > 5%` | 5m |

落地方式：`deploy/grafana/provisioning/alerting/rules.yml`，数据源 uid 固定为 `prometheus`。

**验证口径**：CI 只做 YAML 解析 + 规则 uid 存在性检查 + Grafana 健康检查；
没有验证规则在运行时被 Grafana 成功加载，也没有做告警触发测试。

## 三、模型网关韧性

| 能力 | 实现 |
|---|---|
| 重试 | 429/5xx/网络错误重试 3 次，指数退避（0.5s/1s/2s） |
| 备用模型 | `MODEL_FALLBACK` 环境变量，主模型重试耗尽后试一次 |
| 并发 | `LLM_MAX_CONCURRENCY=8` 信号量 + 20s 排队超时 |
| 会话成本上限 | `CONV_TOKEN_CAP=20000`，Redis 计数，超限转人工 |
| 用量指标 | `llm_tokens_total{direction}` |

验证：`tests/unit/test_budget.py` 两个用例通过（超限抛 `BudgetExceeded`、按会话隔离）。

## 四、Postgres RLS（已实现，范围有限）

迁移 `0007`（资金三表）、`0010`（订单/物流 + 最小权限）、`0011`（tenant_settings 只读）、`0012`（payment_callbacks 授权）已落地：

1. 创建非超级用户角色 `app_rw`，授予表/序列权限
2. 对 `tickets`、`approvals`、`refunds`、`orders`、`shipments` 启用 RLS
3. 策略：`USING (tenant_id = current_setting('app.tenant_id', true)::uuid)`
4. ticket / order 服务连接串使用 `app_rw`；迁移仍用 owner；`app_rw` 只保留资金链路表的权限
5. `get_session` 在事务开头 `SET LOCAL app.tenant_id`；缺 GUC 时不回退

验收：`make rls-check`（以 `app_rw` 运行时连接）验证：探针表（tickets/orders/refunds）跨租户 0 行、无 GUC 0 行、跨租户写入被拒、`app_rw` 读 `users` 被拒。

支付回调：`tests/integration/test_callback.py` 在 order 使用 `app_rw` 的前提下跑通（验签、过期、重复、乱序、version=3），
说明 `0012` 的 `payment_callbacks` INSERT 授权生效。

边界：

- `conversations / messages / documents / chunks` 仍是应用层过滤，不是全库 RLS
- `payment_callbacks` 有 `tenant_id` 但**未启用 RLS**（回调按 `event_id + tenant` 去重，写入只经内部接口）；
  `app_rw` 对该表有 CRUD 权限

## 五、测试与回归

```
66 passed, 5 skipped（集成测试需环境变量）
SMOKE PASS
FEATURE CHECK PASS（refresh/限流/对账/AUTO_FIXED）
CHAT FLOW PASS
```
