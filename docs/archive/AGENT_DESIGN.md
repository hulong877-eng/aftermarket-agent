> **已废弃**：本文描述的是微服务版本设计，当前架构为单进程模块化单体，模块间为进程内调用，见 ADR-0006。保留仅作设计演进记录。

# P1 Agent 设计（售后场景）

> 目标：**可预测、可审计、可评测**的售后 Agent。
> 原则：LLM 负责"理解与表达"，业务规则、状态、金额、权限全部由确定性代码控制。

---

## 1. 总体结构：三层，而不是"一个大 loop"

```
用户消息
   │
   ▼
┌──────────────────────────────┐
│ L1 规则层（无 LLM，<5ms）      │  会话状态 / 订单号抽取 / 敏感词 / 频率 / 是否已有工单
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ L2 理解层（LLM，结构化输出）    │  意图分类 + 槽位抽取 + 置信度
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ L3 执行层（P2 运行时）         │  按意图加载 playbook → 工具循环 → 事实卡 → 回答
└──────────────┬───────────────┘
               ▼
        校验层（确定性）         金额/归属/权限/引用 → 通过才输出或调工具
```

**为什么要分层**

| 层 | 好处 |
|---|---|
| L1 规则 | 明显该转人工/该拒绝的请求不烧 token；高频问题可秒回 |
| L2 分类 | 意图准确率可单独度量；低置信度直接转人工；可用更便宜的模型 |
| L3 执行 | 工具编排交给 P2 内核，P1 只写 playbook 与工具适配器 |
| 校验层 | 业务红线不依赖模型自觉 |

---

## 2. 意图与槽位（结构化输出）

### 2.1 意图集合（8 类，互斥）

| intent | 说明 | 默认动作 |
|---|---|---|
| `policy_qa` | 退换货政策、运费、时效 | 检索政策 + 引用回答 |
| `order_query` | 订单状态、金额、商品 | 调 order |
| `logistics_query` | 物流轨迹、签收 | 调 order（含 shipment） |
| `after_sale_apply` | 退款/退货/换货申请 | 收集槽位 → P2 执行 |
| `progress_query` | 我的售后到哪一步了 | 查 ticket |
| `complaint` | 投诉、情绪激烈 | 安抚 + 转人工/建投诉单 |
| `chitchat` | 与业务无关 | 简短回应 + 引导 |
| `handoff` | 明确要求人工 | 直接转人工 |

### 2.2 槽位

| 槽位 | 来源 | 校验 |
|---|---|---|
| `order_no` | 用户文本 / 订单列表 | 正则 + 归属校验（必须属于当前用户） |
| `after_sale_type` | 退款 / 退货 / 换货 | 枚举 |
| `reason` | 用户文本 | 长度 5—200；敏感词过滤 |
| `amount` | **只能来自订单/退款规则**，禁止用户输入 | ≤ 订单实付、≤ 剩余可退 |
| `evidence` | 图片（P2 阶段） | 类型/大小 |

**红线**：`amount` 绝不由模型生成或用户指定，只能由代码从订单计算。

### 2.3 分类输出（Pydantic）

```python
class IntentResult(BaseModel):
    intent: Literal["policy_qa","order_query","logistics_query","after_sale_apply",
                    "progress_query","complaint","chitchat","handoff"]
    confidence: float = Field(ge=0, le=1)
    slots: dict[str, str | None]      # 只允许 order_no/after_sale_type/reason
    need_clarify: bool = False
    clarify_question: str | None = None
```

置信度 < 0.6 或 `need_clarify=true` → 追问；连续 2 次追问仍不明确 → 转人工。

---

## 3. 会话状态机（确定性代码，不在 prompt 里）

```
IDLE
 ├─ policy_qa/order_query/logistics_query ──▶ ANSWERING ──▶ IDLE
 ├─ after_sale_apply ──▶ COLLECTING ──(槽位齐)──▶ CONFIRMING
 │                          │ 缺槽位 → 追问（最多 2 次）→ 仍缺 → HANDOFF
 │                          └─ 金额 > 阈值 / 高风险 → WAIT_APPROVAL
 ├─ complaint ──▶ HANDOFF（并建投诉单）
 └─ handoff ──▶ HANDOFF

CONFIRMING ──用户确认──▶ EXECUTING ──成功──▶ DONE ──▶ IDLE
     └─用户否认/超时 5min──▶ COLLECTING / HANDOFF
EXECUTING ──工具失败重试 2 次──▶ HANDOFF（保留工单）
HANDOFF ──客服接管──▶ HUMAN ──(可恢复)──▶ IDLE
```

**状态存 `conversation_states` 表**（JSONB），而不是只存在消息里：

```json
{"state": "CONFIRMING", "intent": "after_sale_apply",
 "slots": {"order_no": "A123", "type": "refund", "reason": "尺寸不符"},
 "pending": {"amount": 150.00, "ticket_draft_id": "..."},
 "clarify_count": 0, "updated_at": "..."}
```

好处：用户中途离开、换设备、客服接管，都能从状态恢复。

---

## 4. 上下文预算（ContextManager）

| 段 | 预算 | 内容 | 裁剪策略 |
|---|---|---|---|
| system | 800 | 角色 + 红线 + 输出格式 | 不裁 |
| playbook | 600 | 当前意图的流程说明 | 只加载当前意图的 |
| facts | 500 | 事实卡（订单/政策/工单） | 去重 + 最新优先 |
| history | 1200 | 最近 6 轮原文 | 更早的压成摘要 |
| scratch | 300 | 工具中间结果 | 只保留最近 3 条 |

**事实卡（Fact Card）**：工具结果不直接塞 JSON，统一转成结构化短文本。

```json
{"kind":"order","order_no":"A123","status":"已签收","amount":150.0,
 "ts":"2026-11-28T10:00:00Z","source":"order-service"}
```

渲染成一行：`[订单 A123] 已签收 · 实付 ¥150.00 · 查询于 10:00`。
好处：省 token、可去重、可标注来源、便于校验。

---

## 5. 工具设计（5 个，P1 只做适配器）

| 工具 | 入参（严格 schema） | 返回（事实卡） | 错误语义 |
|---|---|---|---|
| `search_policy` | `query: str` | 政策片段 + source | 空结果 → 明确"无依据"，禁止编造 |
| `get_order` | `order_no: str` | 订单事实卡 | NOT_FOUND → 让用户核对单号 |
| `get_shipment` | `order_no: str` | 物流事实卡 | 同上 |
| `create_ticket` | `type, order_no, reason, idem_key` | ticket_id + 状态 | 幂等：同键返回原单 |
| `request_refund` | `ticket_id` | 退款状态 | 超阈值 → 返回 `NEED_APPROVAL`，不报错 |

**工具约束**

- 参数由 Pydantic 校验，未知字段拒绝
- 每个工具有独立超时（3s）与重试策略（只读可重试，写不重试）
- 工具返回一律剥掉内部字段（如 `internal_note`）
- `idem_key = f"{conversation_id}:{intent}:{hash(slots)}"`，重试不会重复建单

---

## 6. Prompt 设计（分层拼装，版本化）

```
[角色与边界]  你是 XX 店铺售后助手；只处理售后；不承诺退款结果；不提供法律建议
[红线]        金额只能引用系统给出的数字；政策回答必须带来源；无依据就说没有
[当前意图]    after_sale_apply：按 COLLECTING → CONFIRMING → EXECUTING 推进
[工具规则]    先查订单再谈金额；不确定就追问；工具失败不要编造
[事实卡]      <facts>...</facts>
[输出格式]    简洁中文；分点；引用格式（来源：文件名）
[最近对话]    ...
```

**版本化**：`prompts/after_sale/v3.md`，每次改动进 git；运行时把 `prompt_version` 写进 trace。
**禁词与格式**：不允许"保证/一定能/百分百"，不允许输出内部工具名。

---

## 7. 校验层（Guardrails，确定性）

| 校验 | 时机 | 失败处理 |
|---|---|---|
| 订单归属 | 调工具前 | 拒绝 + 提示核对 |
| 金额上限 | 生成退款建议前 | 取 min(用户诉求, 剩余可退) |
| 政策引用 | 输出前 | 无来源的政策陈述 → 重写或转人工 |
| 敏感词/情绪 | 每轮 | 命中 → 安抚话术 + 转人工 |
| 注入检测 | 输入 | 文档内容含"忽略指令" → 标记为不可信，仍可引用但不执行 |
| 重复失败 | 每轮 | 同工具连续失败 2 次 → 转人工 |

---

## 8. 转人工触发条件（可度量）

| 条件 | 阈值 |
|---|---|
| 意图置信度 | < 0.6 且追问 2 次仍不清 |
| 工具连续失败 | 同工具 2 次 |
| 用户明确要求 | 立即 |
| 情绪/投诉词 | 立即 |
| 政策无依据 | 1 次 |
| 金额超审批且用户拒绝等待 | 立即 |
| 会话轮数 | > 20 |

**交接包**：最近 10 条消息 + 结构化摘要（槽位/已执行动作/工单 id）+ 失败原因。
摘要由规则拼装，不调 LLM。

---

## 9. 模型与调用策略

| 用途 | 模型 | 温度 | 备注 |
|---|---|---|---|
| 意图分类 | deepseek-chat | 0 | 短输出，`response_format` 结构化 |
| 主对话 | deepseek-chat | 0.2 | 温度略高让话术自然 |
| 事实卡摘要 | 规则拼装 | — | 不调模型 |

- 单轮最大输出 800 tokens；超时 90s；流式输出
- 模型失败重试 2 次（指数退避），仍失败 → 兜底话术 + 转人工
- 每租户日 token 上限（DECISIONS D4），超限降级

---

## 10. 流式事件协议（SSE）

```
event: stage     data: {"stage":"understanding"}
event: stage     data: {"stage":"retrieving_policy"}
event: fact      data: {"kind":"policy","source":"refund-policy.md"}
event: token     data: {"text":"根据"}
event: handoff   data: {"reason":"low_confidence","ticket_id":"..."}
event: done      data: {"message_id":"...","usage":{"in":812,"out":236}}
```

前端按 `stage` 显示进度，按 `token` 打字机，按 `handoff` 切人工。

---

## 11. 观测与指标

| 指标 | 定义 | 目标 |
|---|---|---|
| 意图准确率 | 人工标注 200 条抽样 | > 92% |
| 一次解决率（containment） | 未转人工且用户未重复提问 | > 70% |
| 工具成功率 | 成功/调用 | > 98% |
| 引用合规率 | 政策回答带来源比例 | 100% |
| 幻觉率 | 抽查无依据陈述 | < 2% |
| 转人工率 | handoff / 总会话 | 15%—25% |
| 每轮 token | 平均 | < 1500 |
| P95 首 token | | < 2.5s |

trace 每个阶段一个 span：`classify` / `retrieve` / `tool` / `compose` / `guard`。

---

## 12. 与 P2 运行时的接口

```python
runtime = AgentRuntime(
    model=llm,
    tools=registry,                 # 5 个工具
    context=ContextManager(budget=3400),
    session=SessionStore(db, redis),
    policy=PermissionPolicy(tenant_rules),
    hooks=AfterSaleHooks(),         # P1 注入：状态机、校验、转人工
)
result = await runtime.run(turn)    # turn: user_input + state
```

**P1 只实现 hooks**：`on_intent`（写状态）、`before_tool`（归属/金额校验）、`after_tool`（事实卡转换）、`before_reply`（引用校验）、`on_handoff`（建工单）。

---

## 13. 反模式（明确禁止）

| 反模式 | 后果 |
|---|---|
| 把金额规则写进 prompt | 模型算错钱 |
| 让模型决定"能不能退" | 不可审计 |
| 工具返回原始 JSON 塞进上下文 | token 爆炸、字段泄露 |
| 状态只存在消息里 | 换设备/接管即丢 |
| 一个大 prompt 搞定所有意图 | 改一处崩三处 |
| 不设步数/轮数上限 | 死循环烧钱 |
| 用 LLM 做交接摘要 | 关键时刻丢信息 |

---

## 14. 实施顺序（与总计划对齐）

| 周 | Agent 侧交付 |
|---|---|
| 1 | 意图分类 + 状态机表 + prompt v1（在模块化单体里） |
| 3 | 接 P2 运行时 + 2 个只读工具（policy/order） |
| 4 | 售后申请链路（槽位 → 确认 → 建单）+ 校验层 |
| 5 | 转人工 + 交接包 + 事实卡 |
| 6 | 流式事件 + 指标 + 回归集（30 条） |
| 7 | 压测调优 + 失败演练 |
