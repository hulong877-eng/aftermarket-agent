#!/usr/bin/env bash
# 两段验收：1) stop worker 任务不丢；2) SIGTERM 后日志出现 draining/drained。
# 前置：CHAT_ASYNC=1，worker 正常，admin/demo 账号可用。
set -euo pipefail
cd "$(dirname "$0")/../.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml)

login() {
  curl -s -X POST http://127.0.0.1:8080/v1/auth/login \
    -H 'Content-Type: application/json' \
    -d "{\"email\":\"$1\",\"password\":\"$2\"}" \
    | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

ADMIN_TOKEN="${ADMIN_TOKEN:-$(login admin@example.com admin12345)}"
TOKEN="${TOKEN:-$(login demo@example.com demo12345)}"

chaos_off() {
  curl -s -X POST http://127.0.0.1:18001/admin/chaos \
    -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
    -d '{"mode":"off","duration":0}' >/dev/null || true
}
cleanup() {
  chaos_off
  "${COMPOSE[@]}" start worker >/dev/null 2>&1 || true
}
trap cleanup EXIT

job_status() {
  curl -s "http://127.0.0.1:8080/v1/chat/jobs/$1" \
    -H "Authorization: Bearer $TOKEN" \
    | python -c 'import json,sys; print(json.load(sys.stdin)["status"])'
}

# 1) 任务不丢
JOB=$(curl -s -X POST http://127.0.0.1:8080/v1/chat/messages \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: survives-$(date +%s)" \
  -d '{"text":"七天无理由怎么算？"}' \
  | python -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job_id",""))')
[ -n "$JOB" ] || { echo "不是异步模式：先 CHAT_ASYNC=1 up -d app worker" >&2; exit 2; }
echo "job=$JOB"
"${COMPOSE[@]}" stop worker >/dev/null
sleep 5
status=$(job_status "$JOB")
echo "stopped status=$status"
[ "$status" = "PENDING" ]
"${COMPOSE[@]}" start worker >/dev/null
for _ in $(seq 1 20); do
  status=$(job_status "$JOB")
  [ "$status" = "DONE" ] && break
  sleep 1
done
echo "after start status=$status"
[ "$status" = "DONE" ]

# 2) draining 日志
for attempt in 1 2 3; do
  echo "drain attempt $attempt"
  "${COMPOSE[@]}" start worker >/dev/null 2>&1 || true
  curl -s -X POST http://127.0.0.1:18001/admin/chaos \
    -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
    -d '{"mode":"timeout","duration":60}' >/dev/null
  JOB=$(curl -s -X POST http://127.0.0.1:8080/v1/chat/messages \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -H "Idempotency-Key: drain-$(date +%s)-$attempt" \
    -d '{"text":"查下 A1001 的物流"}' \
    | python -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job_id",""))')
  [ -n "$JOB" ] || { echo "不是异步模式：先 CHAT_ASYNC=1 up -d app worker" >&2; exit 2; }
  sleep 0.3
  "${COMPOSE[@]}" stop -t 30 worker >/dev/null
  logs="$("${COMPOSE[@]}" logs --no-color --since 2m worker 2>&1 || true)"
  if printf '%s\n' "$logs" | grep -q 'draining:' \
     && printf '%s\n' "$logs" | grep -q 'drained, remaining='; then
    echo "DRAIN PASS"
    printf '%s\n' "$logs" | grep -E 'draining:|drained, remaining=' | tail -2
    echo "SHUTDOWN PASS"
    exit 0
  fi
  chaos_off
done
echo "DRAIN FAIL: 3 attempts" >&2
exit 1
