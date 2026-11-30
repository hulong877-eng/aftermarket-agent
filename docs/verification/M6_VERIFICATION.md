# M6 验收记录：可观测性 / 压测 / 故障演练

日期：2026-11-28

## 一、可观测性

| 项 | 结果 |
|---|---|
| Prometheus 抓取目标 | 6/6 up（gateway/chat/agent/ticket/order/knowledge） |
| 领域指标 | `agent_intent_total`、`tool_calls_total`、`agent_turns_total`、`agent_handoff_total`、`llm_tokens_total`、`sse_connections` |
| Grafana 面板 | 6 个：QPS、P95、5xx 比例、工具调用、意图分布、转人工 |
| 数据源 | 已 provisioning（`deploy/grafana/provisioning`） |

![Grafana 面板](../screenshots/grafana.png)

## 二、100 并发 SSE 压测

方法：容器内运行 `scripts/bench/load_sse.py`，直连 nginx；用预置消息（不打模型）验证连接与推送能力。

| 指标 | 实测 |
|---|---|
| 并发连接 | 100 |
| 成功 | **100** |
| 错误 | **0** |
| 总耗时 | 1.73s |
| 单连接 P95 | **1.52s** |
| 平均 | 1.29s |
| 数据块 | 800 |

## 三、故障演练（order 注入 503）

| 步骤 | 结果 |
|---|---|
| `POST /admin/chaos {mode:error}` | 生效 |
| 用户问“查 A1001 物流” | HTTP **201**，回答“物流查询暂时失败（服务异常），请稍后再试。需要我为您登记工单跟进吗？” |
| 恢复 `mode:off` | 订单接口 200 |

**结论**：下游故障时 Agent 降级为话术，不向用户抛 500。

## 四、SLO 对照

| SLO | 目标 | 实测 | 结论 |
|---|---|---|---|
| SSE 并发 | 100 条在线 | 100/100 成功 | ✅ |
| 5xx 比例 | < 1% | 0（15m 窗口） | ✅ |
| 退款幂等 | 0 重复 | 1000 并发只退 1 笔（M2） | ✅ |
| 故障降级 | 不 500 | 201 + 降级话术 | ✅ |
| CRUD P95 | < 150ms | ticket 53ms / gateway 84ms（含健康检查） | ✅（见下注） |

> 注：Prometheus 里的 P95 按路由聚合，健康检查请求占比高，会拉低数值。
> 真实“首 token 延迟”应在 chat 的 POST 路由上单独建 histogram，列为 M7 改进项。

## 五、诚实标注的缺口

- **Jaeger 已启动（16686）；OTel 在 M7 接入**：M6 当时尚未上报 span，跨服务 trace 从 M7 起可见，见 M7_VERIFICATION.md。
- Grafana 告警规则在 M9 补齐（6 条，见 M9_TRACE_ALERTS.md）。
- 压测用的是回放消息，不含模型调用；真实模型并发上限未测。
- 没有做 Redis/Postgres 故障注入，只做了 order 的 503。

## 六、复现命令

```bash
make up
# Prometheus: http://127.0.0.1:9090/targets
# Grafana:    http://127.0.0.1:3000/d/aftermarket （admin/admin）
make load-sse        # 100 并发 SSE
make chaos           # order 503 降级演练
```
