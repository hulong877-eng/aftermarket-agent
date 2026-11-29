# 简历 bullet（P1，数字均来自实测）

> 项目：电商售后 Agent 平台（单机可部署、多租户）
> 技术栈：Python/FastAPI、PostgreSQL、Redis Streams、Chroma、gRPC、Nginx、Docker Compose、Prometheus/Grafana

## 主 bullet（4 条，按 STAR 压缩）

- 设计并实现 6 服务 + worker 的售后 Agent 平台（gateway/chat/agent/ticket/order/knowledge），
  Docker Compose 单机部署，13 个容器 3.2GB 预算内实测常驻约 0.6GB。

- 落地三层幂等（HTTP Idempotency-Key / 工单唯一键 / 退款唯一键），
  **1000 次并发重复请求只产生 1 张工单、1 笔退款**；退款执行用 outbox + Redis Streams + 消费去重。

- 设计工单状态机与审批流：小额自动通过、大额进审批；支付失败重试 3 次后置 `REFUND_FAILED` 并转人工，
  故障演练中下游 503 时接口返回 **201 + 降级话术**而非 5xx。

- 知识库采用 Chroma + BGE 中文 embedding，服务间用 **gRPC（deadline 3s、metadata 传租户）**，
  REST/gRPC 结果一致、跨租户检索 0 命中；100 并发 SSE 压测 **100/100 成功，P95 1.52s**。

## 备选 bullet（按岗位方向替换）

- 可观测：Prometheus 抓取 6 服务、Grafana 6 面板（QPS/P95/5xx/工具/意图/转人工），
  指标禁用 tenant_id 防基数爆炸，高基数信息只进日志与 trace。

- Agent 侧：意图分类 + 状态机 + 4 工具，金额只由订单计算、政策回答强制带来源；
  实测把“确认”从误分类的 chitchat 修正为状态优先的确定性规则。

- 前后端：原生 JS 聊天页 + 客服工作台，SSE 断线用 `after=seq` 续传，转人工支持接管、回复、交回。

## 面试时主动说的边界

- 单机 Compose，非 K8s；OTel 埋点已接入（M7），gRPC 链路仍缺 span
- 压测用回放消息，真实模型并发上限未测
- Agent 运行时暂内置在 agent-service，接口按 P2 约定，后续抽包

## 一句话版本（简历首行）

> 6 服务售后 Agent 平台：三层幂等（1000 并发只退 1 笔）、状态机审批、gRPC 知识检索、100 并发 SSE（P95 1.52s）。
