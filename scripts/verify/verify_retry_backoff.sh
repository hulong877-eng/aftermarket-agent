#!/usr/bin/env bash
# 前置：worker/order/ticket/gateway 正常，DEMO_MODE=1，admin/demo/boss 账号可用。
# 预期：worker 日志里 attempt 1/2/3，间隔约 2s、4s，attempt 3 后 dead letter，没有 attempt 4。
set -euo pipefail
cd "$(dirname "$0")/../.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml)

login() {
  curl -s -X POST http://127.0.0.1:8080/v1/auth/login \
    -H 'Content-Type: application/json' \
    -d "{\"email\":\"$1\",\"password\":\"$2\"}" \
    | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
json_field() {
  python -c "import json,sys; print(json.load(sys.stdin)[\"$1\"])"
}

ADMIN_TOKEN=$(login admin@example.com admin12345)
DEMO_TOKEN=$(login demo@example.com demo12345)
BOSS_TOKEN=$(login boss@example.com boss12345)

chaos_off() {
  curl -s -X POST http://127.0.0.1:18001/admin/chaos \
    -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
    -d '{"mode":"off","duration":0}' >/dev/null || true
}
trap chaos_off EXIT

order_no=$(curl -s -X POST http://127.0.0.1:18001/admin/orders \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"amount":899.0}' | json_field order_no)
echo "order=$order_no"

ticket_id=$(curl -s -X POST http://127.0.0.1:8080/v1/tickets \
  -H "Authorization: Bearer $DEMO_TOKEN" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: retry-$(date +%s)" \
  -d "{\"order_no\":\"$order_no\",\"type\":\"refund\",\"reason\":\"退避验证\"}" \
  | json_field ticket_id)
echo "ticket=$ticket_id"

curl -s -X POST http://127.0.0.1:18001/admin/chaos \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"mode":"error","duration":120}' >/dev/null

curl -s -X POST "http://127.0.0.1:8080/v1/tickets/$ticket_id/approve" \
  -H "Authorization: Bearer $BOSS_TOKEN" -H 'Content-Type: application/json' \
  -d '{"decision":"approve","note":"退避验证"}' >/dev/null
echo "approved, waiting retries..."
sleep 12

logs="$("${COMPOSE[@]}" logs --no-color --since 5m worker 2>&1 || true)"
printf '%s\n' "$logs" | grep -E 'failed \(attempt|dead letter' | tail -10 || true

printf '%s\n' "$logs" > /tmp/retry-worker.log
python - /tmp/retry-worker.log <<'PY'
import re
import sys
from datetime import datetime

with open(sys.argv[1], encoding="utf-8") as fh:
    lines = fh.read().splitlines()
events = []
for line in lines:
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}).*failed \(attempt (\d+)\)", line)
    if m:
        events.append((datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S,%f"), int(m.group(2))))
dead = [line for line in lines if "dead letter" in line]
assert [n for _, n in events][-3:] == [1, 2, 3], events
assert not any(n >= 4 for _, n in events), events
d1 = (events[-2][0] - events[-3][0]).total_seconds()
d2 = (events[-1][0] - events[-2][0]).total_seconds()
assert 1.5 <= d1 <= 3.5, d1
assert 3.0 <= d2 <= 5.5, d2
assert dead, "没有 dead letter"
print(f"RETRY_BACKOFF PASS gap1={d1:.1f}s gap2={d2:.1f}s dead={len(dead)}")
PY
