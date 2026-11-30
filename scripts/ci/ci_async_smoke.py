"""CI async smoke：202 -> DONE -> assistant，以及用户级 429。"""
from __future__ import annotations

import time
import uuid

import httpx

BASE = "http://127.0.0.1:8080"


def _login(c: httpx.Client, email: str, password: str) -> dict:
    r = c.post(f"{BASE}/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    return r.json()


def _wait(c: httpx.Client, token: str, job_id: str, timeout: float = 60) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = c.get(f"{BASE}/v1/chat/jobs/{job_id}", headers=headers)
        if r.status_code != 200:
            raise AssertionError(f"job status {r.status_code}: {r.text[:200]}")
        data = r.json()
        if data["status"] in ("DONE", "FAILED"):
            return data
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} still PENDING after {timeout}s")


def main() -> int:
    with httpx.Client(timeout=30) as c:
        demo = _login(c, "demo@example.com", "demo12345")
        token = demo["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        key = f"ci-async-{uuid.uuid4()}"
        body = {"text": "七天无理由怎么算？"}
        r = c.post(f"{BASE}/v1/chat/messages", headers={**headers, "Idempotency-Key": key}, json=body)
        assert r.status_code == 202, r.text
        job = r.json()
        assert job["status"] == "PENDING" and job["job_id"], job
        done = _wait(c, token, job["job_id"])
        assert done["status"] == "DONE", done
        msgs = c.get(f"{BASE}/v1/chat/{job['conversation_id']}/messages", headers=headers).json()
        ids = {m["id"] for m in msgs.get("items", [])}
        assert done["result_message_id"] in ids, (done, ids)
        print("async 202->DONE PASS", job["job_id"], done["result_message_id"])

        # 同 key 10 次：同一个 job_id
        ids = set()
        for _ in range(10):
            r = c.post(f"{BASE}/v1/chat/messages", headers={**headers, "Idempotency-Key": key}, json=body)
            assert r.status_code == 202, r.text
            ids.add(r.json()["job_id"])
        assert len(ids) == 1, ids
        print("same-key idempotency PASS", next(iter(ids)))

        # 新游客，用户级 20/min：第 21 次 429 scope=user_rate
        g = c.post(f"{BASE}/v1/auth/guest")
        assert g.status_code in (200, 201), g.text
        gtok = g.json()["access_token"]
        gh = {"Authorization": f"Bearer {gtok}"}
        statuses = []
        first_429 = None
        for i in range(40):
            r = c.post(f"{BASE}/v1/chat/messages",
                       headers={**gh, "Idempotency-Key": f"ci-rate-{i}-{uuid.uuid4()}"},
                       json={"text": "退款多久到账？"})
            statuses.append(r.status_code)
            if r.status_code == 429:
                assert r.json()["data"]["scope"] == "user_rate", r.text
                first_429 = i
                break
        assert first_429 is not None, statuses
        assert statuses[:first_429] == [202] * first_429, statuses
        print("user rate PASS", statuses)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
