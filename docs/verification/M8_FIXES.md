# M8 补齐记录：镜像拆分 / 限流配额 / 审计 / 对账 / 令牌轮换

日期：2026-11-29

## 一、先把“拆容器”说清楚

| 层面 | 之前 | 现在 |
|---|---|---|
| 容器 | 13 个，6 服务各自独立进程 | 不变（本来就独立） |
| 镜像 | **1 张镜像、6 个入口** | **8 张镜像**：gateway/chat/agent/ticket/order/knowledge/worker/migrate |
| 代码 | 每个镜像都含全部 services | **只含自身 service + shared**（Dockerfile 按 `SERVICE` 裁剪） |
| 依赖层 | 全部相同 | 仍共享基础依赖层（torch 仅 knowledge 真正需要，当前为省事统一安装，列为后续优化） |

拆分后验证：`docker images | grep aftermarket` 输出 8 个独立 tag；
各服务镜像里 `services/` 只有自己那一个目录。

## 二、新增的横切能力

| 能力 | 实现 | 验证 |
|---|---|---|
| 限流 | Redis 分钟窗口 `rl:{tenant}:{route}:{minute}` | `/v1/me` 140 次 → 120×200 + **20×429**，带 `retry_after` |
| 月配额 | Redis `quota:{tenant}:{yyyymm}`，阈值来自 `tenant_settings` | 与限流同一拦截点 |
| 认证审计 | `auth_audit`：register/login/login_failed/refresh/logout | 实测 18 条 |
| 业务审计 | `business_audit`：哈希链（prev_hash + sha256） | 实测 5 条（建单/审批/退款回写） |
| 对账 | ticket 调 order `/internal/refunds`，比对同一天工单 | 正常 0 问题；注入“退款成功但工单未回写” → **AUTO_FIXED** |
| Refresh 轮换 | Redis 存 jti，刷新即轮换；旧 token 复用 → 吊销该用户全部会话 | 旧 token 二次使用 → `40102`，新 token 同时失效 |
| 上下文预算 | 单轮输入截断 1000 字、事实卡最多 6 条、单卡 400 字 | 代码路径生效 |
| Prompt 版本 | `conversation_states.prompt_version='v1'` | 落库 |
| 模型并发 | 进程内 `Semaphore(8)` + 20s 排队超时 | 超时返回“模型并发已满” |

## 三、本阶段修的真实问题

| 问题 | 现象 | 修复 |
|---|---|---|
| 每个服务都重下 torch | 8 个镜像构建 10 分钟仍未完成 | `ARG SERVICE` 移到 pip 层之后，依赖层共享 |
| 缺 `reconciliation_issues` 表 | 对账 500 | 补 schema + 迁移 0006 |
| 对账跨天误报 | 所有历史 REFUNDED 工单被报 `missing_refund` | 两侧都按同一天过滤 |
| 单服务镜像缺 gRPC stub | agent 报 `No module named services.knowledge` | stub 移到 `shared/proto`，所有镜像可见 |
| 限流键按分钟固定 | 同分钟重跑测试会直接 429 | 属预期行为，测试前重置或换租户 |

## 四、仍未补的（如实列出）

| 项 | 状态 |
|---|---|
| Grafana 告警规则 | 未配置 |
| 附件上传 | 未实现 |
| 真 token 级流式 | 仍是存后回放 |
| gRPC 链路 trace | 未埋点（HTTP 两跳可见） |
| 物理分库 | 单 Postgres 逻辑隔离 |
| knowledge 之外镜像瘦身 | 仍带 torch 依赖层 |

## 五、复现

```bash
make up
pytest tests/integration   # refresh/限流/对账
python scripts/demo/smoke.py             # 12 项
python scripts/demo/chat_flow.py         # Agent 全链路
```
