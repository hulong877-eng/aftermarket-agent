# 故障演练：order 503 → 监控 → trace → 恢复

> 这不是线上事故，是一次受控演练。时间：2026-11-29 19:05（本机时区）。
> 环境：单机 Docker Compose，本地 Prometheus/Grafana/Jaeger。

## 现象

向 `order` 注入 30 秒 `error` 模式后，查询订单：

```bash
GET /v1/orders/A1001
```

返回 **503**，耗时 **92 ms**（正常为 200）。

## 监控

Prometheus 查询：

```promql
sum by (service) (rate(http_requests_total{status=~"5.."}[5m]))
```

结果：

```
order=0.003389830508474576
```

说明：单次 503 在 5 分钟窗口里只占很小比例，**低流量下 5xx 比例告警不敏感**，需要配合“错误计数 > N”或更长窗口。这是演练暴露出的告警设计问题。

## Trace

Jaeger 查到 trace：

```
traceID = 2194eeb42aa17ba8bd024a46b4ecef0c
spans   = 4
order span duration = 147,893 µs
```

对应 span：

```
GET /v1/orders/{order_no}  (order)  147.9 ms
```

从入口到 order 的链路可见，但当前 instrumentation 没有把 HTTP status 写进 span tag，**只能靠日志与状态码关联，不能只看 trace 判断 503**。这是后续要补的点。

## 根因

不是代码缺陷，是演练注入的 chaos（order 服务返回 503）。

## 处理

```bash
# 关闭 chaos
POST /admin/chaos {"mode":"off"}
```

## 恢复验证

再次查询：

```
GET /v1/orders/A1001 → 200
```

## 后续改进

1. 已补：`SpanStatusMiddleware` 给 span 写 `http.status_code`，5xx 同时打 `error=true`
2. 已补：新增 `5xx-error-count` 告警（5 分钟错误数 > 5），与比例告警并存
3. 已补 `stream_pending_messages` 指标与“积压 > 100 持续 5 分钟”告警
4. 已补 `refund_results_total{status}` 计数与“失败率 > 5%”告警
5. SSE 连接数已有 Gauge（`sse_connections`），但没有按实例维度做容量告警

## 口径

这次演练能证明“告警 → 指标 → trace → 根因 → 恢复”的闭环意识，不能证明生产故障处理经验。
