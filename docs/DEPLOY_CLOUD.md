# 云服务器部署手册

> 目标主机：Ubuntu 22.04 / 24.04，4C8G（2C4G 可用，但见“小内存”一节），磁盘 ≥ 40G。

## 一、首次部署（只做一次）

### 1. 本地准备

```bash
# 确保本地是最新代码，并且测试通过
make test && python scripts/demo/smoke.py
```

代码用 Git 同步（推荐），没有远端仓库就先建一个私有仓库：

```bash
git remote add origin <你的仓库地址>
git push -u origin main
```

### 2. 服务器初始化

```bash
ssh root@<服务器IP>

# 基础工具
apt-get update && apt-get install -y git curl ca-certificates

# 时区
timedatectl set-timezone Asia/Shanghai

# 克隆代码
mkdir -p /opt && cd /opt
git clone <你的仓库地址> aftermarket-agent
cd aftermarket-agent

# 配置密钥（不要提交）
cp .env.example .env
vi .env     # 填 JWT_SECRET（32 字节随机）与 DEEPSEEK_API_KEY
chmod 600 .env
```

生成 JWT_SECRET：

```bash
python3 -c 'import secrets;print(secrets.token_urlsafe(48))'
```

### 3. 一键部署

```bash
bash scripts/ops/deploy.sh --seed
```

脚本会：检查内存/磁盘 → 安装 Docker → 校验 .env → 构建启动 → 等待健康 → 写演示数据 → 自检。
首次构建需要拉基础镜像并安装依赖（含 torch），5–15 分钟。

### 4. 放行端口

云控制台安全组 / 防火墙只放行：

| 端口 | 用途 | 是否对公网 |
|---|---|---|
| 22 | SSH | ✅（建议限制来源 IP） |
| 8080 | 聊天页与 API | ✅ |
| 8443 | HTTPS（自签） | 可选 |
| 3000 / 9090 / 16686 | Grafana / Prometheus / Jaeger | ❌ 走 SSH 隧道 |

服务器本机 ufw（如启用）：

```bash
ufw allow 22/tcp && ufw allow 8080/tcp && ufw --force enable
```

### 5. 验证

浏览器打开 `http://<服务器IP>:8080/`，用 `demo@example.com / demo12345` 登录；
工作台 `http://<服务器IP>:8080/admin.html`。

SSH 隧道看监控：

```bash
ssh -L 3000:127.0.0.1:3000 -L 16686:127.0.0.1:16686 root@<服务器IP>
# 本地打开 http://127.0.0.1:3000/d/aftermarket
```

### 6. 立刻打快照

云控制台 → 实例 → 创建快照。改坏了直接回滚，比重新部署快。

## 二、增量更新（每次改代码）

```bash
# 本地
git add -A && git commit -m "..." && git push

# 服务器
cd /opt/aftermarket-agent && git pull
docker compose --project-directory . -f deploy/compose.yml up -d --build chat   # 只重建改动的服务
```

| 改动 | 命令 |
|---|---|
| 某服务 Python | `up -d --build <服务>` |
| 前端 `web/` | `git pull` 即可（nginx 挂载目录） |
| `.env` / compose | `up -d` |
| 数据库迁移 | `docker compose run --rm migrate` |
| 全量 | `bash scripts/ops/deploy.sh --no-build` |

**不要** `docker compose down -v`，会删数据卷。

## 三、回滚

```bash
# 代码回滚
git log --oneline | head
git checkout <上一个commit>
docker compose --project-directory . -f deploy/compose.yml up -d --build

# 或者用云快照回滚整机
```

## 四、小内存（2C4G）

- 用 `scripts/ops/deploy.sh` 会自动加 4G swap
- 不要在服务器上构建：本地构建推阿里云 ACR，服务器只 `docker compose pull`
- 关掉 Jaeger：`docker compose stop jaeger`，或从 compose 里注释
- 不要开多副本

## 五、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 注册 500，日志报 `Name or service not known` | Docker 守护进程重启后内嵌 DNS 失效 | `docker compose down && docker compose up -d` 重建网络 |
| 拉基础镜像超时 | Docker Hub 不可达 | 配镜像源：`/etc/docker/daemon.json` 加 `registry-mirrors` |
| 8080 打不开 | 安全组未放行 | 控制台加规则 |
| 知识库检索为空 | 没跑 seed_kb | `docker compose exec -T -e BASE=http://nginx gateway python -m scripts.setup.seed_kb`（或在宿主机 `python3 scripts/setup/seed_kb.py`） |
| 模型报 401 | `.env` key 错误或未加载 | 检查 `docker compose exec agent env | grep DEEPSEEK` |
| 磁盘满 | 镜像/日志堆积 | `docker system prune -af`，并给日志加轮转 |

## 六、安全底线

1. `/admin/*` 已从 Nginx 公网路由删除，只监听 `127.0.0.1:18001`；`DEMO_MODE` 只控制接口本身是否可用，不再决定公网是否暴露
2. Grafana 默认密码改掉，且不对公网开放
3. `.env` 权限 600，不进 Git
4. SSH 禁用密码登录，改密钥
5. 定期快照

## 七、改数据库密码（两个角色都要改）

`ticket` 服务用 `app_rw` 连接，普通服务用 `app`：

```sql
ALTER USER app WITH PASSWORD '新密码';
ALTER ROLE app_rw WITH PASSWORD '新密码';
```

然后同步 `.env` 的 `POSTGRES_PASSWORD`，再 `docker compose up -d` 重建。
只改 `app` 会让 ticket 启动后连不上库。

## 八、定时清理游客租户

演示站建议每天清理一次 24 小时前的 guest 租户：

```bash
# crontab -e
0 4 * * * cd /opt/aftermarket-agent && docker compose --project-directory . \
  -f deploy/compose.yml exec -T app python -m scripts.ops.cleanup_guests --apply >> /var/log/guest-cleanup.log 2>&1
```

先不加 `--apply` 跑一次看统计。
