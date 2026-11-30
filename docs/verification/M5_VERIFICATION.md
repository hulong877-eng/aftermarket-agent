# M5 验收记录：聊天页 / 工作台 / 转人工

日期：2026-11-28

## 验收项与结果

| # | 验收项 | 方法 | 结果 |
|---|---|---|---|
| 1 | 聊天页可访问 | `GET /` | 200，页面标题与输入框正常 |
| 2 | 登录并对话 | 浏览器点击登录 → 发送“七天无理由怎么算？” | 回答带 `（来源：refund-policy.md）`，气泡右侧/左侧区分 |
| 3 | 转人工入口 | 点击“转人工” | 顶部提示 + 系统消息“已进入人工队列” |
| 4 | 待接管队列 | `GET /v1/handoff/queue` | 会话出现在队列，消息数正确 |
| 5 | 交接包 | `GET /v1/handoff/{cid}` | 摘要含状态与最近诉求，消息时间线完整 |
| 6 | 客服接管 | 工作台点击“查看” | `assigned_to` 更新，系统消息“客服已接入” |
| 7 | 客服回复 | `POST /v1/chat/agent-reply` | 消息以 `sender_type=agent` 落库，用户侧可见 |
| 8 | 人工模式下机器人静默 | 人工模式再发消息 | 返回 `mode=human` 且 `answer` 为空 |
| 9 | 交回机器人 | `POST /v1/handoff/{cid}/resume` | `mode=bot`，下一条消息机器人恢复回答 |
| 10 | 刷新恢复会话 | 刷新聊天页 | 从 localStorage 恢复 cid，历史消息完整 |

## 界面截图

![聊天页 + 转人工](../screenshots/chat-handoff.png)

![客服工作台](../screenshots/admin-console.png)

截图说明：聊天页展示了“用户提问 → 机器人追问 → 转人工 → 客服接入 → 客服回复”的完整状态；
工作台展示了工单列表（REFUNDED）与待接管会话、交接详情。

## 本阶段修复的缺陷

| 缺陷 | 现象 | 修复 |
|---|---|---|
| nginx 未路由 `/v1/handoff/` | 队列接口返回 404 HTML | 增加 location，指向 chat |
| 刷新后会话丢失 | cid 只在内存里 | localStorage 持久化 cid，刷新后拉历史 |
| 工作台回复按钮被遮挡 | 浏览器自动化点击被覆盖元素拦截 | 增加 Enter 快捷键（也提升真实体验） |

## 设计说明

- **转人工是“模式切换”而不是新系统**：`conversations.mode=bot/human`，客服回复与机器人消息走同一条消息流与同一个 SSE 通道。
- **交接包不调 LLM**：摘要由规则拼装（会话状态 + 最近消息 + 消息数），避免关键时刻模型不稳定。
- **人工模式下 chat 不再调用 agent**：直接落库用户消息并返回，避免机器人“抢话”。
- **状态仍归 agent 独占**：chat 通过 `GET /v1/agent/state/{cid}`（内部令牌）读取，不直接查 `conversation_states`。

## 仍然存在的简化

- SSE 仍是“存后回放”，不是模型 token 级实时流
- 客服侧没有未读计数与消息推送（需手动刷新）
- 交接队列不分页、不按技能路由
- 附件上传未实现（设计里是 P2 阶段）

## 复现命令

```bash
make up && make seed && make seed-kb
python pytest / tests/integration     # API 全流程
# 浏览器：http://127.0.0.1:8080/
# 工作台：http://127.0.0.1:8080/admin.html
```
