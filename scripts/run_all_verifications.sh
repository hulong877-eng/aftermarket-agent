#!/usr/bin/env bash
# 一次跑完五条验证；单条失败不中断，最后汇总。
# 前置：.env 存在、docker 可用、栈已构建。
set -uo pipefail
cd "$(dirname "$0")/.."

STAMP=$(date +%Y%m%d-%H%M)
LOG="docs/verification/runbook-$STAMP.log"
mkdir -p docs/verification
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1

COMPOSE=(docker compose --project-directory . -f deploy/compose.yml -f deploy/compose.scale.yml)
ADMIN_TOKEN=""
NAMES=("readiness" "retry_backoff" "job_survives+drain" "replicas+reaper" "restore")
STATUS=()
SECONDS_USED=()
REASONS=()
FAILED=0

login() {
  curl -s -X POST http://127.0.0.1:8080/v1/auth/login \
    -H 'Content-Type: application/json' \
    -d "{\"email\":\"$1\",\"password\":\"$2\"}" \
    | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

wait_ready() {
  for _ in $(seq 1 60); do
    code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/readyz || true)
    [ "$code" = "200" ] && return 0
    sleep 1
  done
  return 1
}

mode_state() {
  echo "CHAT_ASYNC chat=$("${COMPOSE[@]}" exec -T chat printenv CHAT_ASYNC 2>/dev/null | tr -d '\r' || echo '?')" \
       "worker=$("${COMPOSE[@]}" exec -T worker printenv CHAT_ASYNC 2>/dev/null | tr -d '\r' || echo '?')"
  echo "replicas chat=$("${COMPOSE[@]}" ps --format '{{.Service}}' chat worker 2>/dev/null | grep -c chat || true)" \
       "worker=$("${COMPOSE[@]}" ps --format '{{.Service}}' chat worker 2>/dev/null | grep -c worker || true)"
}

set_mode() {
  local async="$1" scale="$2"
  CHAT_ASYNC="$async" "${COMPOSE[@]}" up -d --scale chat="$scale" --scale agent="$scale" \
    --scale worker="$scale" chat worker
  "${COMPOSE[@]}" restart nginx
  wait_ready
}

step() {
  local idx="$1" name="$2"; shift 2
  echo "=== [$idx/5] $name ==="
  local start=$SECONDS
  if "$@"; then
    STATUS+=("PASS"); REASONS+=("")
  else
    STATUS+=("FAIL"); REASONS+=("见上方输出")
    FAILED=$((FAILED + 1))
  fi
  SECONDS_USED+=("$((SECONDS - start))")
}

preflight() {
  echo "=== [0/5] preflight ==="
  [ -f .env ] || { echo ".env 不存在"; return 1; }
  command -v docker >/dev/null || { echo "docker 不可用"; return 1; }
  curl -fsS http://127.0.0.1:8080/healthz >/dev/null || { echo "healthz 不可用"; return 1; }
  return 0
}

run_readiness() {
  set_mode 0 1 || { echo "切同步模式失败"; mode_state; return 1; }
  ./scripts/verify_readyz.sh
}

run_retry() {
  set_mode 0 1 || { echo "切同步模式失败"; mode_state; return 1; }
  ./scripts/verify_retry_backoff.sh
}

run_async_checks() {
  set_mode 1 1 || { echo "切异步模式失败"; mode_state; return 1; }
  export TOKEN="$(login demo@example.com demo12345)"
  ./scripts/verify_job_survives.sh || return 1
  ./scripts/verify_drain.sh || return 1
}

run_replicas() {
  CHAT_ASYNC=1 ./scripts/scale_up.sh || { echo "scale_up 失败"; mode_state; return 1; }
  export TOKEN="$(login demo@example.com demo12345)"
  ./scripts/ci_reaper_dup.py || return 1
  python scripts/check_replicas.py || return 1
}

cleanup() {
  CHAT_ASYNC=0 ./scripts/scale_down.sh >/dev/null 2>&1 || true
  CHAT_ASYNC=0 "${COMPOSE[@]}" up -d --scale chat=1 --scale agent=1 --scale worker=1 chat worker >/dev/null 2>&1 || true
  "${COMPOSE[@]}" restart nginx >/dev/null 2>&1 || true
  "${COMPOSE[@]}" exec -T redis redis-cli DEL delayed:events >/dev/null 2>&1 || true
  if [ -n "$ADMIN_TOKEN" ]; then
    curl -s -X POST http://127.0.0.1:18001/admin/chaos \
      -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
      -d '{"mode":"off","duration":0}' >/dev/null 2>&1 || true
  fi
}

run_restore() {
  cleanup
}
trap cleanup EXIT

if preflight; then
  step 1 readiness run_readiness
  step 2 retry_backoff run_retry
  step 3 job_survives+drain run_async_checks
  step 4 replicas+reaper run_replicas
  step 5 restore run_restore
else
  echo "preflight FAIL，后续跳过"
  STATUS=("FAIL"); SECONDS_USED=(0); REASONS=("preflight 失败")
  FAILED=1
fi

echo ""
echo "===== SUMMARY ====="
for i in "${!STATUS[@]}"; do
  printf "[%d] %-20s %-4s %ss  %s\n" "$((i + 1))" "${NAMES[$i]}" \
    "${STATUS[$i]}" "${SECONDS_USED[$i]}" "${REASONS[$i]}"
done
echo "总计 ${#STATUS[@]} 条 / 失败 ${FAILED} 条"
echo "日志: $LOG"
[ "$FAILED" -eq 0 ] && exit 0 || exit 1
