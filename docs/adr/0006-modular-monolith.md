# ADR 0006：模块化单体

## 背景

早期版本按网关、chat、agent、ticket、order、knowledge 拆成 6 个服务，用 Nginx 和 HTTP/gRPC 连接。单机部署下，跨服务事务、内部 token、DNS/端口、镜像构建和排障成本高于收益；多副本也没有真正验证过。

## 决策

- 单进程 `app` 挂 auth/chat/agent/ticket/order/knowledge 六个模块，模块之间只调 service 函数。
- 一个 `worker` 旁挂，消费 outbox/Redis Streams，执行退款、通知、重试。
- 请求路径用 `tenant_session`（`app_rw` + `app.tenant_id`）；迁移、seed、worker、reaper 等系统任务用 `system_session`（owner）。
- 跨模块禁止直接 import 对方 store，边界由 `tests/boundaries` 检查。

## 代价

- `app_rw` 权限从资金表扩大到 auth/chat/knowledge 等请求路径表。
- app 进程故障不隔离：任何模块崩溃都会影响全部入口。
- 不能按模块独立扩容或独立发布，滚动更新粒度是整个 app。
- 单进程仍是单机部署，不宣称高可用。

## 什么条件下会重新拆分

- 有独立团队负责某个模块，发布节奏不同。
- 某个模块有明确的独立伸缩需求（例如知识检索 CPU/内存远高于其他模块）。
- 需要独立故障域，且团队能承担网关、注册发现、MQ、分布式追踪的运维成本。
