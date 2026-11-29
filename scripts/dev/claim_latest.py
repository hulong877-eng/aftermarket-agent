"""接管队列中最新会话并以客服身份回复（演示用）。"""
from __future__ import annotations

import httpx

BASE = "http://127.0.0.1:8080"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        items = c.get("/v1/handoff/queue", headers=h).json()["items"]
        if not items:
            print("queue empty")
            return 1
        cid = items[0]["id"]
        c.post(f"/v1/handoff/{cid}/claim", headers=h)
        r = c.post("/v1/chat/agent-reply",
                   json={"conversation_id": cid, "text": "您好，我是客服小林，退款问题我来跟进，请稍等。"},
                   headers=h)
        print("cid:", cid, "reply:", r.status_code)
        return 0 if r.status_code == 201 else 1


if __name__ == "__main__":
    raise SystemExit(main())
