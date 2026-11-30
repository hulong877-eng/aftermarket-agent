#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml -f deploy/compose.scale.yml)

echo "current: $( "${COMPOSE[@]}" ps --format json chat agent worker 2>/dev/null | grep -c '"Service"' || true ) tasks"
"${COMPOSE[@]}" up -d --scale chat=1 --scale agent=1 --scale worker=1
"${COMPOSE[@]}" restart nginx
echo "scaled down: chat=1 agent=1 worker=1；nginx 已重启"
