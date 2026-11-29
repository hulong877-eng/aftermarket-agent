"""调试单轮：打印 intent/answer/state。"""
from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8080"
text = sys.argv[1] if len(sys.argv) > 1 else "我要退款"


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=120) as c:
        tok = c.post("/v1/auth/login",
                     json={"email": "demo@example.com", "password": "demo12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        r = c.post("/v1/chat/messages", json={"text": text}, headers=h)
        print(r.status_code)
        print(json.dumps(r.json(), ensure_ascii=False, indent=2)[:800])
        cid = r.json().get("conversation_id")
        if cid:
            msgs = c.get(f"/v1/chat/{cid}/messages", headers=h).json()["items"]
            for m in msgs[-4:]:
                print(m["role"], "|", m["content"][:200])
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
