"""验证 P0/P1 补齐项：refresh 轮换、限流、对账。"""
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
    with httpx.Client(base_url=BASE, timeout=30) as c:
        r = c.post("/v1/auth/login", json={"email": "admin@example.com", "password": "admin12345"})
        tok = r.json()
        access, refresh = tok["access_token"], tok["refresh_token"]
        h = {"Authorization": f"Bearer {access}"}
        check("login returns refresh", bool(refresh))

        # 刷新轮换
        r = c.post("/v1/auth/refresh", json={"refresh_token": refresh})
        check("refresh rotates", r.status_code == 200 and r.json()["refresh_token"] != refresh,
              r.text[:80])
        new_refresh = r.json()["refresh_token"] if r.status_code == 200 else ""

        # 旧 token 复用 -> 401 且强制下线
        r = c.post("/v1/auth/refresh", json={"refresh_token": refresh})
        check("reuse rejected", r.status_code == 401 and r.json().get("code") == 40102, r.text[:120])

        # 被吊销后，新 refresh 也应失效
        r = c.post("/v1/auth/refresh", json={"refresh_token": new_refresh})
        check("all revoked after reuse", r.status_code == 401, r.text[:80])

        # 限流：/v1/me 每分钟 120
        r = c.post("/v1/auth/login", json={"email": "admin@example.com", "password": "admin12345"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        codes: dict[int, int] = {}
        for _ in range(140):
            rr = c.get("/v1/me", headers=h)
            codes[rr.status_code] = codes.get(rr.status_code, 0) + 1
        check("rate limited", codes.get(429, 0) > 0, str(codes))
        if codes.get(429):
            last = c.get("/v1/me", headers=h)
            check("retry_after present", "retry_after" in last.text, last.text[:100])

        # 对账：正常应 0 问题
        r = c.post("/v1/tickets/reconcile", headers=h)
        check("reconcile runs", r.status_code == 200, r.text[:120])

        # 造一个“退款成功但工单未回写”：把一张 REFUNDED 改回 APPROVED，再对账
        import subprocess

        psql = (
            "docker exec aftermarket-postgres-1 psql -U app -d aftermarket -t -A -c "
            "\"UPDATE tickets SET status='APPROVED' WHERE id = "
            "(SELECT ticket_id FROM refunds WHERE created_at::date = CURRENT_DATE LIMIT 1) RETURNING id;\""
        )
        out = subprocess.run(["wsl", "-d", "Ubuntu", "-u", "root", "--", "bash", "-lc", psql],
                             capture_output=True, text=True)
        broken = out.stdout.strip().splitlines()[-1] if out.stdout.strip() else ""
        if broken:
            r = c.post("/v1/tickets/reconcile", headers=h)
            items = r.json().get("items", [])
            check("reconcile auto-fixes writeback",
                  any(i["status"] == "AUTO_FIXED" for i in items), str(items[:2]))

    print("\nFEATURE CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
