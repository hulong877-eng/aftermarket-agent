#!/usr/bin/env bash
# 首次部署 / 增量部署脚本（Ubuntu 22.04/24.04）
# 用法：sudo bash scripts/deploy.sh [--no-build] [--seed]
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/aftermarket-agent}"
COMPOSE="docker compose --project-directory $APP_DIR -f $APP_DIR/deploy/compose.yml"
cd "$APP_DIR"

info() { echo -e "\033[1;34m[deploy]\033[0m $*"; }
die() { echo -e "\033[1;31m[deploy] $*\033[0m" >&2; exit 1; }

# ---------- 1. 基础检查 ----------
info "检查系统与资源"
[ -f /etc/os-release ] || die "不是 Linux"
. /etc/os-release
[ "${ID}" = "ubuntu" ] || echo "警告：当前系统 ${ID} ${VERSION_ID}，脚本按 Ubuntu 编写"

MEM_GB=$(free -g | awk '/^Mem:/{print $2}')
DISK_AVAIL=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
info "内存 ${MEM_GB}G，根分区可用 ${DISK_AVAIL}G"
[ "$DISK_AVAIL" -ge 20 ] || die "磁盘不足 20G，先清理或扩容"

# 小内存机器加 swap
if [ "$MEM_GB" -lt 7 ] && [ ! -f /swapfile ]; then
  info "内存 < 7G，创建 4G swap"
  fallocate -l 4G /swapfile && chmod 600 /swapfile
  mkswap /swapfile && swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------- 2. 安装 Docker ----------
if ! command -v docker >/dev/null 2>&1; then
  info "安装 Docker"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi
docker compose version >/dev/null 2>&1 || die "缺少 docker compose 插件：apt-get install -y docker-compose-plugin"

# ---------- 3. 配置检查 ----------
[ -f .env ] || die "缺少 .env：cp .env.example .env 并填入真实密钥"
chmod 600 .env
for key in JWT_SECRET INTERNAL_TOKEN POSTGRES_PASSWORD GRAFANA_PASSWORD PAYMENT_MOCK_SECRET DEEPSEEK_API_KEY; do
  val=$(grep -E "^${key}=" .env | head -1 | cut -d= -f2-)
  [ -n "$val" ] || die ".env 缺少 ${key}"
  case "$key" in
    JWT_SECRET|INTERNAL_TOKEN)
      [ ${#val} -ge 32 ] || die "${key} 至少 32 字符"
      ;;
    PAYMENT_MOCK_SECRET)
      [ ${#val} -ge 16 ] || die "${key} 至少 16 字符"
      ;;
  esac
  if echo "$val" | grep -qi '^change_me'; then
    die "${key} 仍是 CHANGE_ME 占位符"
  fi
  if [ "$key" = "DEEPSEEK_API_KEY" ]; then
    mock=$(grep -E '^LLM_MOCK=' .env | head -1 | cut -d= -f2)
    if [ "${mock:-0}" != "1" ] && echo "$val" | grep -q '^sk-x'; then
      die "DEEPSEEK_API_KEY 是占位符；演示请设 LLM_MOCK=1，或填入真实 key"
    fi
  fi
done

# 压缩包解压后目录可能缺少执行位
chmod -R a+rX data 2>/dev/null || true

# ---------- 4. 启动 ----------
if [ "${1:-}" = "--no-build" ]; then
  info "跳过构建，直接启动"
  $COMPOSE up -d
else
  info "构建并启动（首次会下载依赖，约 5-10 分钟）"
  $COMPOSE up -d --build
fi

info "等待服务健康（最多 180s）"
for i in $(seq 1 60); do
  unhealthy=$($COMPOSE ps --format '{{.Name}} {{.Status}}' | grep -c 'starting\|unhealthy' || true)
  [ "$unhealthy" -eq 0 ] && break
  sleep 3
done

$COMPOSE ps

# ---------- 5. 初始化数据 ----------
if [ "${2:-}" = "--seed" ] || [ "${1:-}" = "--seed" ]; then
  info "写入演示数据"
  $COMPOSE exec -T gateway python -m scripts.seed
  info "写入知识库（首次要加载模型，约 10-20 秒）"
  python3 - <<'PY'
import json, urllib.request, pathlib
BASE = "http://127.0.0.1:8080"
def post(path, body, token=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers=h)
    return json.load(urllib.request.urlopen(req, timeout=180))
tok = post("/v1/auth/login", {"email": "demo@example.com", "password": "demo12345"})["access_token"]
for f in sorted(pathlib.Path("data/kb").glob("*.md")):
    r = post("/v1/knowledge/ingest", {"title": f.stem, "source": f.name,
                                     "text": f.read_text(encoding="utf-8")}, tok)
    print("kb:", f.name, r.get("status"), r.get("chunks"))
PY
fi

# ---------- 6. 自检 ----------
info "自检"
curl -fsS http://127.0.0.1:8080/healthz && echo
if curl -fsS http://127.0.0.1:8080/healthz >/dev/null; then
  info "部署完成：http://<公网IP>:8080/"
  info "工作台：http://<公网IP>:8080/admin.html"
  info "Grafana 请走 SSH 隧道：ssh -L 3000:127.0.0.1:3000 root@<IP>"
else
  die "自检失败，查看：$COMPOSE logs --tail=50"
fi
