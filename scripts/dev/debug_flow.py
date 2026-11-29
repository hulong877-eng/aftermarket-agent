"""逐轮打印，定位 M4 流程失败点。"""
from __future__ import annotations

import httpx

BASE = "http://127.0.0.1:8080"
TURNS = ["七天无理由怎么算？", "帮我查下 A1001 的物流", "我要退款", "A1003 尺寸不合适", "确认"]


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=180) as c:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        cid = None
        for t in TURNS:
            body = {"text": t}
            if cid:
                body["conversation_id"] = cid
            r = c.post("/v1/chat/messages", json=body, headers=h)
            print("=" * 50)
            print("Q:", t, "->", r.status_code)
            if r.status_code != 201:
                print("ERR:", r.text[:300])
                continue
            data = r.json()
            cid = data["conversation_id"]
            print("intent:", data.get("intent"), "state:", data.get("state"))
            msgs = c.get(f"/v1/chat/{cid}/messages", headers=h).json()["items"]
            print("A:", msgs[-1]["content"][:220])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
