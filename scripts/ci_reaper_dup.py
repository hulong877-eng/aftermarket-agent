"""造一个 RUNNING 超时 job，验证 reaper 只写一条兜底消息。

前置：
  CHAT_ASYNC=1，worker/chat 正常，数据库可 exec。
预期：
  status=FAILED，error=timeout，assistant 兜底消息恰好 1 条。
本轮不执行；需要 75 秒以上真实等待。
"""
from __future__ import annotations

import os
import subprocess
import time

import httpx

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8080")
TOKEN = os.environ.get("TOKEN", "")
COMPOSE = ["docker", "compose", "--project-directory", ".", "-f", "deploy/compose.yml"]


def sql(statement: str) -> str:
    return subprocess.run([*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "app",
                           "-d", "aftermarket", "-tAc", statement],
                          capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    if not TOKEN:
        raise SystemExit("需要导出 TOKEN")
    with httpx.Client(timeout=30) as c:
        h = {"Authorization": f"Bearer {TOKEN}"}
        r = c.post(f"{BASE}/v1/chat/messages", headers={**h, "Idempotency-Key": f"reaper-{time.time()}"},
                   json={"text": "七天无理由怎么算？"})
        r.raise_for_status()
        job = r.json()["job_id"]
        cid = r.json()["conversation_id"]
        print("job", job)

    # 抢在 worker 处理前改成 RUNNING，并把 started_at 回拨 200 秒
    sql(f"UPDATE chat_jobs SET status='RUNNING', started_at=now()-interval '200 seconds' "
        f"WHERE id='{job}'")
    time.sleep(75)

    with httpx.Client(timeout=10) as c:
        h = {"Authorization": f"Bearer {TOKEN}"}
        status = c.get(f"{BASE}/v1/chat/jobs/{job}", headers=h).json()
        msgs = c.get(f"{BASE}/v1/chat/{cid}/messages", headers=h).json()["items"]
    fallback = [m for m in msgs if m.get("sender_type") == "assistant"
                and "处理超时" in m.get("content", "")]
    print(f"status={status['status']} error={status.get('error')} fallback={len(fallback)}")
    assert status["status"] == "FAILED"
    assert status.get("error") == "timeout"
    assert len(fallback) == 1
    print("REAPER_DUP PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
