"""M4 端到端：咨询 → 查物流 → 申请退款 → 确认 → 工单退款 → SSE 续传。

前提：make up、make seed、make seed-kb、make reset-demo（保证 A1003 未退）。
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
ADMIN_BASE = os.environ.get("ADMIN_BASE", "http://127.0.0.1:18001")
ok = True


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


def send(c: httpx.Client, h: dict, text: str, cid: str | None) -> dict:
    body = {"text": text}
    if cid:
        body["conversation_id"] = cid
    r = c.post("/v1/chat/messages", json=body, headers=h, timeout=120)
    if r.status_code != 201:
        print("send failed:", r.status_code, r.text[:200])
        return {}
    return r.json()


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=120) as c, \
            httpx.Client(base_url=ADMIN_BASE, timeout=10) as admin:
        r = c.post("/v1/auth/login", json={"email": "demo@example.com", "password": "demo12345"})
        r.raise_for_status()
        tok = r.json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}

        # 造单接口只绑 127.0.0.1:18001，登录仍走 gateway
        a = c.post("/v1/auth/login", json={"email": "admin@example.com", "password": "admin12345"})
        if a.status_code != 200:
            print("ADMIN LOGIN FAIL:", a.text[:120])
            return 1
        admin_h = {"Authorization": f"Bearer {a.json()['access_token']}"}

        r = admin.post("/admin/orders", json={"amount": 59.9}, headers=admin_h)
        if r.status_code != 201:
            print(f"造单失败（可能 DEMO_MODE=0）：{r.status_code} {r.text[:120]}")
            return 1
        order_no = r.json()["order_no"]
        check("fresh order", True, order_no)

        r1 = send(c, h, "七天无理由怎么算？", None)
        check("policy answer", bool(r1) and r1.get("conversation_id"), r1.get("intent", ""))
        if not r1:
            print("\nCHAT FLOW FAIL (first turn failed)")
            return 1
        cid = r1.get("conversation_id")
        r = c.get(f"/v1/chat/{cid}/messages", headers=h)
        msgs = r.json()["items"]
        check("policy cites source", any("md" in m["content"] for m in msgs), msgs[-1]["content"][:80])

        r2 = send(c, h, "帮我查下 A1001 的物流", cid)
        check("logistics answer", bool(r2), r2.get("intent", ""))

        r3 = send(c, h, "我要退款", cid)
        check("ask order no", bool(r3) and "订单号" in r3.get("answer", ""), r3.get("answer", "")[:60])

        r4 = send(c, h, f"{order_no} 我要退款，尺寸不合适", cid)
        check("confirm prompt", bool(r4) and "确认" in r4.get("answer", ""), r4.get("answer", "")[:80])

        r5 = send(c, h, "确认", cid)
        check("ticket created", bool(r5) and "工单" in r5.get("answer", ""), r5.get("answer", "")[:100])

        # 退款异步执行：轮询工单直到 REFUNDED
        final = "?"
        r = c.get(f"/v1/tickets?order_no={order_no}&limit=5", headers=h)
        items = r.json().get("items", [])
        if items:
            tid = items[0]["id"]
            for _ in range(40):
                t = c.get(f"/v1/tickets/{tid}", headers=h).json()
                final = t.get("status", "?")
                if final in ("REFUNDED", "REFUND_FAILED"):
                    break
                time.sleep(0.5)
        check("refund executed", final == "REFUNDED", final)

        # SSE：只读第一条流，验证事件类型
        url = r5.get("stream_url") or r1.get("stream_url")
        events = []
        with c.stream("GET", url, headers=h) as s:
            for line in s.iter_lines():
                if line.startswith("event:"):
                    events.append(line.split(":", 1)[1].strip())
                if "done" in events:
                    break
        check("sse events", "token" in events and "done" in events, str(events[:6]))

        if cid:
            r = c.get(f"/v1/chat/{cid}/messages", headers=h)
            roles = [m["role"] for m in r.json()["items"]]
            check("history stored", roles.count("user") >= 3 and roles.count("assistant") >= 3, str(roles))

    print("\nCHAT FLOW", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
