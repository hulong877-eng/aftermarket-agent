# 电商售后 Agent 平台

[![ci](https://github.com/hulong877-eng/aftermarket-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/hulong877-eng/aftermarket-agent/actions/workflows/ci.yml)

> 过程证据在 [docs/verification/README.md](docs/verification/README.md)：M2–M9 的实测记录、失败与修复，不是一次性生成的结论。
>
> **Frozen at v1.0.0**：功能已冻结，后续只修 bug，不再加功能。

三个可验证数字：

- 一致性：1000 并发重复提交 → 1 单 1 退款
- 安全：5 张资金表 RLS，跨租户读 0 行、跨租户写被拒
- 性能：45 请求 P95 592ms；列表查询索引 38.5ms → 0.14ms

一个可单机部署的多租户售后 Agent：消费者聊天咨询/查单/申请退款，客服处理工单，主管审批大额退款。

**Agent 只负责理解与表达，金额、状态、权限、审批全部由确定性代码控制。**

## 架构

```

浏览器 ──HTTP/SSE──▶ Nginx ──▶ gateway（JWT/租户/配额/审计）

                                   │

              ┌────────────────────┼────────────────────┐

              ▼                    ▼                    ▼

           chat（会话/SSE）      ticket（状态机/审批）   order（订单/退款 mock）

              │ HTTP+SSE           │ outbox              │

              ▼                    ▼                    ▼

           agent（意图/工具/校验）─▶ worker（退款/通知）  Postgres / Redis / Chroma

              │ gRPC

              ▼

          knowledge（BGE + 向量检索）

```

| 服务 | 职责 | 数据所有权 |

|---|---|---|

| gateway | 认证、租户、限流配额、认证审计 | tenants/users/tenant_settings/idempotency |

| chat | 会话、消息、SSE 续传、转人工 | conversations/messages |

> SSE 用于消息回放与断线续传，不是模型 token 级实时流；主链路先返回完整回答，再由 SSE 按消息回放。

| agent | 意图、状态机、工具编排、引用校验 | conversation_states |

| ticket | 工单状态机、审批、对账、outbox | tickets/events/approvals/audit/outbox |

| order | 订单、物流、退款 mock | orders/shipments/refunds |

| knowledge | 文档入库、切分、向量检索（gRPC） | documents/chunks + Chroma |

| worker | 退款执行、通知、失败重试 | notifications/consumed_events |

## 关键设计

- **三层幂等**：HTTP `Idempotency-Key` → 工单唯一键 → 退款唯一键；1000 并发只产生 1 单 1 笔退款（手工脚本验证，非 CI 门禁）。

- **状态机在代码里**：`IDLE→COLLECTING→CONFIRMING→EXECUTING→WAIT_APPROVAL→DONE/HANDOFF`，模型只提议，代码裁决。

- **一致性**：本地事务 + outbox + Redis Streams + 消费去重 + 对账；不做 2PC。

- **降级**：下游 503 时返回 201 + 兜底话术并转人工，不向用户抛 5xx。

- **多租户**：所有业务表带 `tenant_id`，跨租户返回 404；知识库按租户过滤。

- **可观测**：Prometheus 6 服务、Grafana 6 面板 + 6 条告警、OTel→Jaeger 跨服务 trace。

## 快速开始

```bash

cp .env.example .env      # 填 JWT / INTERNAL / POSTGRES / GRAFANA / PAYMENT_MOCK / DEEPSEEK 六项

make up                   # 构建并启动 14 个常驻容器（migrate 是一次性 job，仅 HTTP）

make seed                 # 演示租户/用户/订单

make seed-kb              # 灌知识库

make smoke                # 端到端冒烟

```

| 入口 | 地址 |

|---|---|

| 聊天页 | http://127.0.0.1:8080/ |

| 工作台 | http://127.0.0.1:8080/admin.html |

| Grafana | http://127.0.0.1:3000/d/aftermarket（仅服务器本机） |

| Prometheus | http://127.0.0.1:9090/targets（仅服务器本机） |

| Jaeger | http://127.0.0.1:16686（仅服务器本机） |

> 以上监控端口只绑定**服务器本机 127.0.0.1**，需 `ssh -L` 隧道访问；公网只开放 8080。

演示账号（四个角色，互不复用）：

| 账号 | 密码 | 角色 | 能做什么 |

|---|---|---|---|

| `demo@example.com` | `demo12345` | customer（消费者） | 聊天、查单、申请退款 |

| `staff@example.com` | `staff12345` | agent（客服） | 工作台接管、回复 |

| `boss@example.com` | `boss12345` | supervisor（主管） | 审批大额退款 |

| `admin@example.com` | `admin12345` | admin（管理员） | 仅本机演练：造单/故障注入 |

工作台入口：`/admin.html`（仅 agent/supervisor 可进，消费者会被重定向）。

> **演示账号共用 `demo-shop`**：用 `demo@example.com` 登录会看到其他人留下的会话与工单。聊天页的「游客体验」会为每位访客创建独立租户，预置 A1001/A1003 与三篇政策文档；游客只有消费者角色，转人工后的接管和审批流需用 staff/boss 账号演示。

游客租户 24 小时后可清理：`make cleanup-guests`（先看统计可去掉 `--apply`）。

`/admin/*` 只在 `127.0.0.1:18001` 暴露，公网不可达；演练脚本需在服务器本机执行。

公开演示建议 `DEMO_MODE=0`；需要演练时在本机临时设为 1。

未配置 `DEEPSEEK_API_KEY`（或 `LLM_MOCK=1`）时进入演示模式：意图分类走关键词兜底，工具调用仍真实执行；面试时按这个口径说明，不要声称模型分类。

## 验证

```bash

make test          # 66 passed；5 个集成测试默认跳过，CI 中带 env 执行

python scripts/smoke.py            # 端到端；DEMO_MODE=0 时跳过故障注入与退款

python scripts/chat_flow.py        # Agent 全链路（真实模型，需显式关闭 LLM_MOCK）

python scripts/verify_features.py  # refresh/限流/对账

make load-sse                      # 100 并发 SSE

python scripts/failure_drill.py    # 退款失败 → REFUND_FAILED

python scripts/load_idempotency.py A1005   # 1000 并发同键，断言 1 单 1 退款

python bench/bench_chat.py --n 45 --concurrency 6 --tenants 3   # QPS/P50/P95/P99

```

验收记录与实测数据见 [docs/verification/](docs/verification/)。

## 租户隔离（RLS）

`tickets / approvals / refunds / orders / shipments` 启用 Postgres 行级安全，**ticket 与 order 服务直接用 `app_rw` 登录连接**，
不存在“没有租户上下文就退回 owner”的开关：

- 策略：`tenant_id = current_setting('app.tenant_id')`，未注入时返回 0 行
- 注入：请求进入时按 JWT（或内部 `X-Tenant-Id`）设置 `app.tenant_id`
- 跨租户写入由数据库拒绝，不依赖应用层过滤
- 探针：`make rls-check`（与运行时一样用 `app_rw` 连接）

`conversations / messages / documents / chunks` 仍是应用层过滤；`app_rw` 只保留资金链路相关表的权限（读不到 `users`）。

## 范围与边界

**做**：单机 Docker Compose、6 服务 + worker、多租户、幂等与审批、gRPC 检索、SSE、支付回调验签/去重/乱序、可观测、故障降级。

**不做（明确）**：K8s、物理分库、多供应商模型路由、附件上传、token 级流式、OIDC/SSO。

RLS 覆盖资金五表（tickets/approvals/refunds/orders/shipments）；多副本负载均衡、CI 之外的压测仍未做，见 [docs/verification/M9_TRACE_ALERTS.md](docs/verification/M9_TRACE_ALERTS.md)。

## 文档

| 目录 | 内容 |

|---|---|

| [docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md) | 概要设计：分层、选型、拆分、通信、非功能 |

| [docs/FINAL_DESIGN.md](docs/FINAL_DESIGN.md) | 详细设计：接口、DDL、状态迁移、错误码 |

| [docs/METHODOLOGY.md](docs/METHODOLOGY.md) | 从项目中抽出的可复用方法论 |

| [docs/adr/](docs/adr/) | 关键决策记录（gRPC、代码组织与锁） |

| [docs/verification/](docs/verification/) | 每个阶段的验收记录与实测数据 |

| [docs/archive/](docs/archive/) | 早期方案（已归档） |

