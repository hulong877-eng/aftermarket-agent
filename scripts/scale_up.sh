#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose --project-directory . -f deploy/compose.yml -f deploy/compose.scale.yml)

echo "current: $( "${COMPOSE[@]}" ps --format json chat agent worker 2>/dev/null | grep -c '"Service"' || true ) tasks"
"${COMPOSE[@]}" up -d --scale chat=2 --scale agent=2 --scale worker=2
"${COMPOSE[@]}" restart nginx
echo "scaled: chat=2 agent=2 worker=2；nginx 已重启"
