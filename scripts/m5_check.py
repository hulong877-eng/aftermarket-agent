"""M5 验收：转人工全流程 + 静态页可访问。"""
from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:8080"
ok = True


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=120) as c:
        r = c.get("/")
        check("chat page served", r.status_code == 200 and "售后助手" in r.text)
        r = c.get("/admin.html")
        check("admin page served", r.status_code == 200 and "客服工作台" in r.text)

        r = c.post("/v1/auth/login", json={"email": "demo@example.com", "password": "demo12345"})
        tok = r.json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}

        r = c.post("/v1/chat/messages", json={"text": "你们几点上班？我想找人"}, headers=h)
        check("bot replies", r.status_code == 201, r.text[:80])
        cid = r.json()["conversation_id"]

        r = c.post(f"/v1/handoff/{cid}/request", headers=h)
        check("request handoff", r.status_code == 200 and r.json()["mode"] == "human")

        r = c.post("/v1/chat/messages", json={"conversation_id": cid, "text": "有人吗"}, headers=h)
        check("bot muted in human mode", r.status_code == 201 and r.json()["mode"] == "human"
              and r.json()["answer"] == "")

        r = c.get("/v1/handoff/queue", headers=h)
        ids = [x["id"] for x in r.json()["items"]]
        check("in handoff queue", cid in ids, f"{len(ids)} items")

        r = c.get(f"/v1/handoff/{cid}", headers=h)
        d = r.json()
        check("handoff package", bool(d.get("summary")) and any(m["sender_type"] == "user" for m in d["messages"]))

        r = c.post(f"/v1/handoff/{cid}/claim", headers=h)
        check("claim", r.status_code == 200, r.text[:80])

        r = c.post("/v1/chat/agent-reply",
                   json={"conversation_id": cid, "text": "您好，我是客服小林，请讲。"},
                   headers=h)
        check("agent reply", r.status_code == 201, r.text[:80])

        msgs = c.get(f"/v1/chat/{cid}/messages", headers=h).json()["items"]
        check("reply visible to user", any(m["sender_type"] == "agent" and "客服小林" in m["content"] for m in msgs))

        r = c.post(f"/v1/handoff/{cid}/resume", headers=h)
        check("resume bot", r.status_code == 200 and r.json()["mode"] == "bot")

        r = c.post("/v1/chat/messages", json={"conversation_id": cid, "text": "七天无理由怎么算"}, headers=h)
        check("bot back", r.status_code == 201 and bool(r.json().get("answer")), r.json().get("answer", "")[:60])

    print("\nM5 CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
