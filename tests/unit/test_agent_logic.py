from services.agent.runtime import ORDER_RE, _cite_check, _fallback_intent


def test_order_regex():
    assert ORDER_RE.search("订单 A1001 要退款").group(0) == "A1001"


def test_fallback_after_sale():
    r = _fallback_intent("我要退款，订单 A1002")
    assert r["intent"] == "after_sale_apply"
    assert r["slots"]["order_no"] == "A1002"


def test_fallback_handoff():
    assert _fallback_intent("我要投诉，转人工")["intent"] == "handoff"


def test_cite_added_when_policy_without_source():
    out = _cite_check("七天无理由从签收次日起算。", ["[政策] refund-policy.md：7 天"])
    assert "来源" in out


def test_cite_kept_when_source_present():
    text = "七天无理由（来源：refund-policy.md）"
    assert _cite_check(text, ["[政策] refund-policy.md：7 天"]) == text
