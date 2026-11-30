# ADR-0002：agent → knowledge 链路使用 gRPC

- 状态：**已废弃（被 ADR-0006 取代）**
- 日期：2026-11-28
- 决策人：项目负责人
- 关联：P1 电商售后 Agent 平台、`proto/knowledge.proto`

> `proto/` 已删除，knowledge 改为进程内调用；本文只保留设计演进记录。

## 背景

P1 有 5 个业务服务，对外必须是 REST + SSE（浏览器与流式协议）；对内存在一条**高频、强类型、低延迟**的调用：`agent-service` 在每轮对话里可能要调用 `knowledge-service` 检索 1—3 次。

当前约束：

- 单人开发，总工期 8 周，M3 之前必须能演示
- 单机 Docker Compose，无 K8s、无服务网格
- 需要能讲清"为什么用/为什么不用"，而不是"为了用而用"

## 决策

**只在这条链路上使用 gRPC**，其余全部保持 HTTP/JSON。

- 服务：`KnowledgeService`，三个方法
  - `Search`：向量 + 关键词检索，返回片段、出处、分数
  - `Ingest`：文档入库，立即返回 `job_id`（解析在 worker 异步完成）
  - `Health`：供 Compose healthcheck 与探活
- 传输：容器网络内 `knowledge-service:50051`，**不对外暴露**，因此不需要 Nginx `grpc_pass`
- 元数据约定：`x-tenant-id`、`x-trace-id`、`x-request-id` 通过 gRPC metadata 透传
- 超时：`Search` 3s、`Ingest` 30s，**调用方必须设置 deadline**
- 代码生成：stub 预生成后提交（`knowledge_service/pb/`），镜像内不装 protoc
- 契约变更：改 proto 必须重新生成 stub，并在 PR 里说明兼容性

## 理由

1. **强类型契约**：检索请求/响应字段固定，proto 比 JSON 更能防低级错误
2. **性能**：二进制编码 + HTTP/2 多路复用，高频调用下开销更低（本项目规模下不是主要收益，但方向正确）
3. **可讲性**：能引出 deadline、metadata、错误码映射、proto 版本兼容等真实问题
4. **风险可控**：只影响一条链路，接不进去可以整体回退，不拖累其他服务

## 后果

**正面**

- 内部检索链路有明确契约与超时语义
- 面试可展开"对外 REST、对内 gRPC"的取舍

**负面**

- 增加 protobuf 工具链与 stub 生成步骤
- 调试需要 `grpcurl`，日志不是明文 JSON
- Python 侧需要 `grpc.aio` 额外 server（FastAPI 不直接承载 gRPC）

**中性**

- 需要维护两套错误模型：gRPC status → HTTP 状态码的映射

## 止损线（必须遵守）

- **起点**：2026-11-28
- **期限**：**4 个自然日**（至 2026-12-02）
- 期限内必须完成：proto 定稿、stub 生成、Search/Health 跑通、deadline 生效（已完成冒烟）
- **未达标则回退 HTTP**：
  1. （已废弃）不保留 `proto/`，当前知识检索为进程内函数调用
  2. `knowledge-service` 暴露 `POST /v1/knowledge/search`（JSON）
  3. `agent-service` 增加 `KnowledgeClient` 适配器，实现两种后端，配置切换
- 回退不影响 M3 及之后里程碑

## 备选方案（已评估）

| 方案 | 结论 | 原因 |
|---|---|---|
| 全部 HTTP/JSON | 可行 | 最简单；但少一个能讲深的点 |
| 全部 gRPC（含对外） | 否决 | 浏览器需 grpc-web + Envoy；与 SSE 冲突 |
| GraphQL | 否决 | 为查询灵活性引入复杂度，本场景不需要 |
| 消息队列做检索 | 否决 | 检索是同步请求-响应，队列增加延迟 |

## 后续

- 若后续上 k3s：Service 暴露 gRPC 端口，Ingress 需支持 HTTP/2
- 若以后要把 knowledge 开放给外部：增加 `grpc-gateway` 或 REST 包装，不直接暴露 gRPC
- 监控：gRPC 侧记录 `grpc_status`、耗时、deadline 剩余，接入 Prometheus
