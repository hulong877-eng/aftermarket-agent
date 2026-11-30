#!/usr/bin/env bash
# 手动模拟滚动重启：Compose 没有 Deployment，只能“先扩、等健康、再缩”。
# 用法：./scripts/rolling_restart.sh chat
set -euo pipefail

SERVICE="${1:-chat}"
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml -f deploy/compose.scale.yml)

if [ "$SERVICE" = "order" ]; then
  echo "order 不能这样扩：18001 是宿主机固定端口，请先把 /admin/* 收进 nginx" >&2
  exit 1
fi

current="$("${COMPOSE[@]}" ps --format json "$SERVICE" | grep -c '"Service"' || true)"
[ "$current" -ge 1 ] || current=1
next=$((current + 1))

echo "scale $SERVICE: $current -> $next"
"${COMPOSE[@]}" up -d --no-deps --wait --scale "$SERVICE=$next" "$SERVICE"

echo "scale $SERVICE: $next -> $current"
"${COMPOSE[@]}" up -d --no-deps --wait --scale "$SERVICE=$current" "$SERVICE"
"${COMPOSE[@]}" restart nginx
echo "done: $SERVICE"
