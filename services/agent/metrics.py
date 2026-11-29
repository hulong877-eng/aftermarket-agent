"""Agent 领域指标。"""
from prometheus_client import Counter, Histogram

INTENT = Counter("agent_intent_total", "意图分布", ["intent"])
TOOLS = Counter("tool_calls_total", "工具调用", ["tool", "status"])
TURNS = Counter("agent_turns_total", "Agent 轮次结果", ["outcome"])
HANDOFF = Counter("agent_handoff_total", "转人工", ["reason"])
LLM_TOKENS = Counter("llm_tokens_total", "模型 token", ["direction"])
LLM_CALLS = Counter("llm_calls_total", "模型调用次数")
TURN_SECONDS = Histogram("agent_turn_seconds", "Agent 轮次耗时（含模型）", ["intent"],
                         buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21))
