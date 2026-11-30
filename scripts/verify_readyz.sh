#!/usr/bin/env bash
# 前置：栈已启动，/readyz 当前 200；有 docker compose 权限。
# 预期：pause 后 503，unpause 后恢复 200。
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml)

unpause() {
  "${COMPOSE[@]}" unpause postgres >/dev/null 2>&1 || true
}
trap unpause EXIT

code=$(curl -s -o /tmp/ready-before.json -w '%{http_code}' http://127.0.0.1:8080/readyz)
echo "before: $code $(cat /tmp/ready-before.json)"
[ "$code" = "200" ]

"${COMPOSE[@]}" pause postgres
sleep 2
code=$(curl -s -o /tmp/ready-down.json -w '%{http_code}' http://127.0.0.1:8080/readyz)
echo "paused: $code $(cat /tmp/ready-down.json)"
[ "$code" = "503" ]

unpause
for _ in $(seq 1 30); do
  code=$(curl -s -o /tmp/ready-after.json -w '%{http_code}' http://127.0.0.1:8080/readyz)
  [ "$code" = "200" ] && break
  sleep 1
done
echo "recovered: $code $(cat /tmp/ready-after.json)"
[ "$code" = "200" ]
echo "READYZ PASS"
