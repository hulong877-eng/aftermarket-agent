#!/usr/bin/env bash
# 前置：CHAT_ASYNC=1，worker 正常，admin/消费者账号可登录。
# 预期：worker 停止时日志出现 "draining:" 和 "drained, remaining="。
# 说明：drain 只证明没有立即 cancel；任务不丢另有 verify_job_survives.sh。
set -euo pipefail
cd "$(dirname "$0")/.."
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

for attempt in 1 2 3; do
  echo "attempt $attempt"
  "${COMPOSE[@]}" start worker >/dev/null 2>&1 || true
  curl -s -X POST http://127.0.0.1:18001/admin/chaos \
    -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
    -d '{"mode":"timeout","duration":60}' >/dev/null

  JOB=$(curl -s -X POST http://127.0.0.1:8080/v1/chat/messages \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -H "Idempotency-Key: drain-$(date +%s)-$attempt" \
    -d '{"text":"查下 A1001 的物流"}' \
    | python -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job_id",""))')
  [ -n "$JOB" ] || { echo "当前不是异步模式，先 CHAT_ASYNC=1 up -d chat worker" >&2; exit 2; }
  echo "job=$JOB"

  sleep 0.3
  "${COMPOSE[@]}" stop -t 30 worker >/dev/null
  logs="$("${COMPOSE[@]}" logs --no-color --since 2m worker 2>&1 || true)"
  if printf '%s\n' "$logs" | grep -q 'draining:' \
     && printf '%s\n' "$logs" | grep -q 'drained, remaining='; then
    echo "DRAIN PASS"
    printf '%s\n' "$logs" | grep -E 'draining:|drained, remaining=' | tail -2
    exit 0
  fi
  echo "drain log not found, retry"
  chaos_off
done

echo "DRAIN FAIL: 3 attempts" >&2
exit 1
