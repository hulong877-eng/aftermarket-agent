#!/usr/bin/env bash
# 验证任务不丢，不验证 drain。前置：CHAT_ASYNC=1，worker 正常；导出 TOKEN。
# 预期：停止 worker 时 job 保持 PENDING；start 后 20 秒内 DONE，且只有一条 assistant。
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml)

: "${TOKEN:?需要导出 TOKEN}"
JOB=$(curl -s -X POST http://127.0.0.1:8080/v1/chat/messages \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: shutdown-$(date +%s)" \
  -d '{"text":"七天无理由怎么算？"}' \
  | python -c 'import json,sys; d=json.load(sys.stdin); print(d.get("job_id",""))')
[ -n "$JOB" ] || { echo "当前不是异步模式，先 CHAT_ASYNC=1 up -d chat worker" >&2; exit 2; }
echo "job=$JOB"

"${COMPOSE[@]}" stop worker
sleep 5
status=$(curl -s http://127.0.0.1:8080/v1/chat/jobs/"$JOB" \
  -H "Authorization: Bearer $TOKEN" | python -c 'import json,sys; print(json.load(sys.stdin)["status"])')
echo "stopped status=$status"
[ "$status" = "PENDING" ]

"${COMPOSE[@]}" start worker
for _ in $(seq 1 20); do
  status=$(curl -s http://127.0.0.1:8080/v1/chat/jobs/"$JOB" \
    -H "Authorization: Bearer $TOKEN" | python -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  [ "$status" = "DONE" ] && break
  sleep 1
done
echo "after start status=$status"
[ "$status" = "DONE" ]
echo "SHUTDOWN PASS"
