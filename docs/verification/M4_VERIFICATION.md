# M4 验收记录：Agent 运行时 + 会话/SSE 全链路

日期：2026-11-28

## 验收项与结果

| # | 验收项 | 方法 | 结果 |
|---|---|---|---|
| 1 | 政策咨询带引用 | 问“七天无理由怎么算？” | 回答含 `（来源：refund-policy.md）` |
| 2 | 工具调用（物流） | “帮我查下 A1001 的物流” | `get_shipment` → 顺丰 SF1234… 已签收 |
| 3 | 缺槽位追问 | “我要退款” | “请提供订单号（例如 A1001）” |
| 4 | 确认前复述金额 | 提供订单号后 | “将为订单 T635920 办理退款，金额 ¥59.90…确认请回复确认” |
| 5 | 确认后建单 | “确认” | 工单创建，状态 APPROVED |
| 6 | 退款最终态 | 轮询工单 | **REFUNDED**（worker 执行） |
| 7 | SSE 事件 | 读 `stream_url` | `stage` / `token`×N / `done` |
| 8 | 会话持久化 | 拉消息列表 | user/assistant 各 5 条，顺序正确 |
| 9 | 每次运行独立订单 | `/admin/orders` 新建 | 不依赖 seed 数据，可重复跑 |

## 本阶段修复的真实缺陷

| 缺陷 | 现象 | 根因 | 修复 |
|---|---|---|---|
| messages 缺列 | 发消息 500：`column sender_type does not exist` | schema/迁移没跟上详细设计 | 迁移 0004 补 `sender_type/message_id/attachment_keys` |
| nginx 起不来 | `host not found in upstream "agent"` | 只声明了 gateway/order 依赖 | 补全 6 个上游的 depends_on |
| 首检索超时 | agent 报 `DEADLINE_EXCEEDED` | 模型冷加载 4.8s > 3s deadline | knowledge 启动时同步预热模型 |
| 中文 header 崩溃 | `'ascii' codec can't encode` | 分类器把 type 返回成“退款”，被塞进幂等键 header | 类型归一化映射为 refund/return/exchange |
| 测试误判 | 断言永远失败 | `POST /v1/chat/messages` 响应里没有 answer 字段 | 响应增加 `answer`，同时便于前端直用 |
| 测试数据耗尽 | “已无可退金额”导致假失败 | 固定订单被反复退 | 新增 `POST /admin/orders`，每次流程用新订单 |

## 设计取舍（M4 范围内）

- **Agent 运行时暂时内置在 `services/agent/runtime.py`**：接口按 P2 的 `AgentRuntime` 约定写，
  后续抽包时只替换 import；这是计划内的临时状态，不是架构漂移。
- **意图分类与主对话是两次模型调用**：分类可单独观测、失败可降级为关键词规则。
- **确认态与补单号态不依赖分类器**：状态为 CONFIRMING/COLLECTING 时用确定性规则命中，
  避免“确认”被识别成 chitchat（已实际发生并修复）。
- **退款只对 refund/return 触发**：exchange/complaint 只建单并通知，不产生退款事件。
- **SSE 目前是“存后回放”**：回答完整生成后按 12 字分块推送；真实 token 级流式在 M5 接模型流。

## 仍然存在的简化

- 交接（转人工）只改状态，未实现客服接管与交接包接口
- 会话列表/历史分页只做了按 seq 增量
- 没有 prompt 版本管理与 A/B（M6 接评测）
- 工具调用数上限 4 步，未做 token 预算裁剪

## 复现命令

```bash
make up
make seed
make seed-kb
python scripts/demo/chat_flow.py     # 全链路（自动建新订单）
python scripts/debug_flow.py    # 逐轮打印
```
