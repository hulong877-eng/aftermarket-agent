# M2 验收记录：工单状态机 / 审批 / 幂等 / outbox / worker

日期：2026-11-28

## 验收项与结果

| # | 验收项 | 方法 | 结果 |
|---|---|---|---|
| 1 | 小额工单自动通过并退款 | `scripts/demo/smoke.py`：A1003（¥59.90 ≤ 阈值 200） | 201 → APPROVED → **REFUNDED** |
| 2 | 大额工单需审批 | A1002（¥899 > 200） | 201 → **WAIT_APPROVAL** |
| 3 | 审批后执行退款 | supervisor/admin 调 approve | APPROVED → **REFUNDED** |
| 4 | HTTP 幂等重放 | 同 Idempotency-Key 二次提交 | 同 ticket_id，`replayed=true` |
| 5 | 业务幂等（同订单同类型） | 换 Idempotency-Key 重复提交 | 返回原工单，不新建 |
| 6 | **1000 次并发幂等** | `scripts/bench/load_idempotency.py A1005`（并发 25） | 1000×201，**1 张工单、1 笔退款**，6.77s |
| 7 | 退款失败 → 重试 → 失败态 | `pytest / scripts/demo/chaos_drill.py`：chaos=error 后审批 | 3 次重试后 **REFUND_FAILED**，死信 1 条 |
| 8 | 事件投递 | outbox 轮询 → Redis Stream | 未发布 outbox **0** |
| 9 | 消费去重 | `consumed_events` | 重复事件被跳过 |
| 10 | 通知落库 | worker 写 `notifications` | 4 条（含退款成功/失败） |

数据库核对（验收时）：

```
refunds         = 3   （A1003 / A1002 / A1005，各 1）
notifications   = 4
outbox 未发布    = 0
stream:dead     = 1   （故障演练产生）
```

## 本阶段修复的真实缺陷

| 缺陷 | 现象 | 根因 | 修复 |
|---|---|---|---|
| 幂等表缺列 | `column request_hash does not exist` → 500 | schema.sql 与详细设计不同步 | 补 `request_hash/status_code/resource_id` + 迁移 0002 |
| 缺 `consumed_events` | worker 每条事件失败 3 次进死信 | 表只写在设计文档，未进 schema | 补表 + 迁移 0003 |
| 流被清空后 worker 卡死 | `NOGROUP` 后不再消费 | 重置演示数据删了 stream | worker 捕获 NOGROUP 自动重建消费组 |
| 审批事件缺金额 | refund 接口 422，重试 3 次进死信 | approve 分支只传 ticket_id | 审批时查金额一并入事件 |
| 失败回写 500 | `REFUND_FAILED` 写不进去 | 迁移校验把 `(REFUND_FAILED→REFUND_FAILED)` 判为非法 | 改为“任一来源可迁移即可” |
| nginx 502 | 重建容器后全部 502 | nginx 启动时缓存了上游 IP | 重建后重启 nginx（已写入操作习惯） |

## 仍然存在的简化（M2 范围内）

- outbox 投递器是**单实例轮询**（`FOR UPDATE SKIP LOCKED` 已具备多实例安全，但未验证多副本）
- worker 用“重新入队”实现重试，未使用 `XAUTOCLAIM` 处理消费者崩溃遗留的 pending
- 对账 job 仅提供 order 侧退款查询接口，ticket 侧比对逻辑待 M4
- 审批只校验角色，未校验“不能审批自己创建的工单”

## 复现命令

```bash
make reset-demo                 # 清空工单/退款/事件并重灌种子
python scripts/demo/smoke.py         # 10+ 项冒烟
python scripts/bench/load_idempotency.py A1005
python pytest / scripts/demo/chaos_drill.py
```
