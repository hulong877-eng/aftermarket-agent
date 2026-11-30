# 验证记录（按阶段）

测试数量随迭代变化，以仓库根目录 `pytest -q` 的输出为准。

数字来自本机实测；文内标注了可复跑脚本，手工压测与 CI 门禁分开写。

| 文档 | 覆盖 | 关键数字 |
|---|---|---|
| [M2_VERIFICATION.md](M2_VERIFICATION.md) | 工单状态机、审批、三层幂等、outbox/worker | 1000 并发（手工脚本，非 CI 门禁）→ 1 单 1 退款 |
| [M3_VERIFICATION.md](M3_VERIFICATION.md) | 知识库、中文 embedding、Chroma、gRPC | REST/gRPC 结果一致；跨租户 0 命中；冷启 4.79s |
| [M4_VERIFICATION.md](M4_VERIFICATION.md) | Agent 运行时、工具、引用校验、SSE | 默认 `LLM_MOCK=1`；真实模型链路为手工验证 |
| [M5_VERIFICATION.md](M5_VERIFICATION.md) | 聊天页、工作台、转人工 | 浏览器实测截图；接管/回复/交回 |
| [M6_VERIFICATION.md](M6_VERIFICATION.md) | 指标、面板、压测、故障演练 | 历史手工压测 100/100 SSE、P95 1.52s（非 CI 门禁） |
| [M7_VERIFICATION.md](M7_VERIFICATION.md) | OTel trace、HTTP 收口 | 14 spans / 2 services；HTTP only（TLS 已移除） |
| [M8_FIXES.md](M8_FIXES.md) | 镜像拆分、限流配额、审计、对账、令牌轮换 | 429 限流；AUTO_FIXED 对账；refresh 重用吊销 |
| [M9_TRACE_ALERTS.md](M9_TRACE_ALERTS.md) | trace 关联、告警规则、模型网关韧性 | 6 条告警（配置静态检查）；RLS 覆盖 tickets/approvals/refunds/orders/shipments |
| [CALLBACK.md](CALLBACK.md) | mock 支付回调：验签、时间窗、去重、乱序 | 4 个单测 + 1 个 E2E |
| [DB_PERF.md](DB_PERF.md) | 索引前后、深分页、连接池 | 38.5ms → 0.14ms；offset 12.4ms vs keyset 0.09ms |
| [INCIDENT_DRILL.md](INCIDENT_DRILL.md) | order 503 的监控/trace/恢复演练 | 503、traceID、span `http.status_code=503`、恢复 200 |

## 复跑入口

```bash
make test
python scripts/demo/smoke.py
python scripts/demo/chat_flow.py
pytest tests/integration
make load-sse
python pytest / scripts/demo/chaos_drill.py
python scripts/bench/load_idempotency.py A1005
python bench/bench_chat.py --n 45 --concurrency 6 --tenants 3
```
