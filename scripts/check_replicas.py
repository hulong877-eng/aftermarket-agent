"""多副本验收：入口 chat、内部 agent、worker consumer、DB 连接数。

前置：
    ./scripts/scale_up.sh
    # 等 chat/agent 健康后 nginx 已重启
"""
from __future__ import annotations

import collections
import os
import subprocess
import sys
from pathlib import Path

import httpx

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8080")
COMPOSE = ["docker", "compose", "--project-directory", ".", "-f", "deploy/compose.yml",
           "-f", "deploy/compose.scale.yml"]


def _internal_token() -> str:
    env = Path(".env")
    if not env.exists():
        print("缺少 .env，无法读取 INTERNAL_TOKEN", file=sys.stderr)
        raise SystemExit(2)
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("INTERNAL_TOKEN="):
            return line.split("=", 1)[1].strip()
    print(".env 中没有 INTERNAL_TOKEN", file=sys.stderr)
    raise SystemExit(2)


def _docker(*args: str, env: dict | None = None) -> str:
    return subprocess.run([*COMPOSE, *args], capture_output=True, text=True,
                          check=False, env=env).stdout


def main() -> int:
    internal_token = _internal_token()
    with httpx.Client(timeout=20) as c:
        login = c.post(f"{BASE}/v1/auth/login",
                       json={"email": "demo@example.com", "password": "demo12345"})
        login.raise_for_status()
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        first = c.post(f"{BASE}/v1/chat/messages", headers=h,
                       json={"text": "七天无理由怎么算？"})
        first.raise_for_status()
        cid = first.json()["conversation_id"]

        entry = collections.Counter()
        for _ in range(30):
            r = c.get(f"{BASE}/v1/chat/{cid}/messages", headers=h)
            r.raise_for_status()
            entry[r.headers.get("X-Instance", "unknown")] += 1

    code = (
        "import json, os, httpx\n"
        "for _ in range(30):\n"
        "    r = httpx.get('http://agent:8000/v1/agent/whoami', "
        "headers={'X-Internal-Token': os.environ['INTERNAL_TOKEN']})\n"
        "    r.raise_for_status()\n"
        "    print(json.dumps(r.json()))\n"
    )
    env = {**os.environ, "INTERNAL_TOKEN": internal_token}
    out = _docker("exec", "-T", "chat", "python", "-c", code, env=env)
    internal = collections.Counter()
    for line in out.splitlines():
        if line.startswith("{"):
            import json

            internal[json.loads(line)["instance"]] += 1

    consumers_out = _docker("exec", "-T", "redis", "redis-cli",
                            "XINFO", "CONSUMERS", "stream:events", "worker")
    consumers = sum(1 for line in consumers_out.splitlines() if line.startswith("name"))

    db_raw = _docker("exec", "-T", "postgres", "psql", "-U", "app", "-d", "aftermarket",
                     "-tAc", "SELECT count(*) || '/' || current_setting('max_connections') "
                     "FROM pg_stat_activity").strip()
    try:
        used, maximum = (int(x) for x in db_raw.split("/", 1))
    except ValueError:
        used, maximum = 0, 1

    print(f"entry_lb: {dict(entry)}")
    print(f"internal_lb: {dict(internal)}")
    print(f"worker_consumers: {consumers}")
    print(f"db_connections: {used}/{maximum}")

    ok = (
        len(entry) >= 2 and min(entry.values()) >= 5
        and len(internal) >= 2 and min(internal.values()) >= 5
        and consumers >= 2
        and used < maximum * 0.9
    )
    print("distribution", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
