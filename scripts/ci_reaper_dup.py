"""造一个 RUNNING 超时 job，验证 reaper 只写一条兜底消息。

前置：
  CHAT_ASYNC=1，worker 至少 2 个，数据库可 exec。
预期：
  status=FAILED，error=timeout，assistant 兜底消息恰好 1 条，日志 reaped 只出现一次。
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


def docker(*args: str) -> str:
    return subprocess.run([*COMPOSE, *args], capture_output=True, text=True, check=False).stdout


def sql(statement: str) -> str:
    return docker("exec", "-T", "postgres", "psql", "-U", "app",
                  "-d", "aftermarket", "-tAc", statement).strip()


def worker_count() -> int:
    out = docker("ps", "worker", "--format", "{{.Service}}")
    return sum(1 for line in out.splitlines() if line.strip() == "worker")


def main() -> int:
    if not TOKEN:
        raise SystemExit("需要导出 TOKEN")
    if worker_count() < 2:
        print("需要先跑 scale_up.sh：worker 实例 < 2", file=__import__("sys").stderr)
        raise SystemExit(2)

    with httpx.Client(timeout=30) as c:
        h = {"Authorization": f"Bearer {TOKEN}"}
        job = cid = None
        for attempt in range(3):
            r = c.post(f"{BASE}/v1/chat/messages",
                       headers={**h, "Idempotency-Key": f"reaper-{time.time()}-{attempt}"},
                       json={"text": "七天无理由怎么算？"})
            r.raise_for_status()
            resp = r.json()
            if "job_id" not in resp:
                print("当前不是异步模式。先执行：\n"
                      "  CHAT_ASYNC=1 docker compose -f deploy/compose.yml "
                      "-f deploy/compose.scale.yml up -d chat worker\n"
                      f"实际返回: {resp}", file=__import__("sys").stderr)
                raise SystemExit(2)
            job = resp["job_id"]
            cid = resp["conversation_id"]
            changed = sql(
                "UPDATE chat_jobs SET status='RUNNING', started_at=now()-interval '200 seconds' "
                f"WHERE id='{job}' AND status='PENDING' RETURNING 1")
            if changed == "1":
                print("job", job, "attempt", attempt + 1)
                break
            print("job already processed, resubmit")
        else:
            raise SystemExit("3 次都没抢到 PENDING job")

        time.sleep(75)
        status = c.get(f"{BASE}/v1/chat/jobs/{job}", headers=h).json()
        msgs = c.get(f"{BASE}/v1/chat/{cid}/messages", headers=h).json()["items"]

    fallback = [m for m in msgs if m.get("sender_type") == "assistant"
                and "处理超时" in m.get("content", "")]
    reaped = sum(1 for line in docker("logs", "--no-color", "worker").splitlines()
                 if f"chat job {job} reaped" in line)
    print(f"status={status['status']} error={status.get('error')} "
          f"fallback={len(fallback)} reaped={reaped}")
    assert status["status"] == "FAILED"
    assert status.get("error") == "timeout"
    assert len(fallback) == 1
    assert reaped == 1
    print("REAPER_DUP PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
