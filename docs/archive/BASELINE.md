> **已废弃**：M1 历史基线，非当前架构。当前架构见 ADR-0006。

# 环境基线（M1 前）

> M1 历史基线，非当前架构。当前架构见 ADR-0006。

记录日期：2026-11-28
用途：后续每加一个服务都对照这份基线，防止资源与启动时间失控。

## 主机

| 项 | 值 |
|---|---|
| Python | 3.11.0 (AMD64) |
| C 盘可用 | 50.6 GB |
| E 盘可用 | 93.4 GB |
| Docker 数据 | `E:\docker-data.img`（8GB ext4，loop 挂载 `/var/lib/docker`，overlay2） |

## Docker（WSL2 Ubuntu）

| 项 | 值 |
|---|---|
| Engine | 29.1.3 |
| Compose | v2.40.3 |
| Storage driver | overlay2 |
| 已有镜像 | postgres:16 (468MB)、chromadb/chroma:latest (640MB)、nginx:1.27 (192MB)、redis:7-alpine (39.6MB)、python:3.11-slim (待记录) |
| 启动方式 | `dockerd` 手动启动；重启 WSL 后需重新 `mount -o loop` |

## Python 依赖（已安装）

fastapi、uvicorn、sqlalchemy、asyncpg、alembic、pydantic-settings、structlog、
prometheus-client、opentelemetry、tenacity、httpx、grpcio、grpcio-tools、
redis、pytest、pytest-asyncio、import-linter、ruff

## 模型与密钥

| 项 | 值 |
|---|---|
| 模型 API | DeepSeek `deepseek-chat`，已验证可用（0.67s 往返） |
| 密钥位置 | `.env`（gitignore，不进镜像） |
| 本地 embedding 缓存 | `C:\Users\22287\.cache\huggingface\hub`（3 个模型，1.15GB），容器内计划只读挂载 |

## 已完成的前置实验

| 实验 | 结果 |
|---|---|
| SSE 经 Nginx 缓冲 | **必须关 `proxy_buffering`**：开=3.21s 一次性到达；关=0.04s 首块、0.3s/块；详见 `experiments/sse/RESULT.md` |

## 待验证（进入对应里程碑前）

| 项 | 计划 |
|---|---|
| embedding 在容器内加载 | 构建 knowledge 镜像时挂载 HF 缓存并实测；失败则改用 API embedding |
| gRPC Health 在容器内 | knowledge 镜像构建后，用 `grpc_health_probe` 或自写探针验证 |
| SSE 在真实 Nginx + h2 下 | M1 用实际配置 `curl -N` 复验；必要时 SSE 独立 server 块并关 h2 |
| Chroma 持久化与租户过滤 | M3 接入时验证 |

## 完成标准（M1）

```bash
make up        # 全服务 healthy
make migrate   # 空库 → head，可 downgrade
make smoke     # healthz / metrics / SSE / gRPC Health
make test      # 骨架测试全绿
```

## M1 实测（2026-11-28）

| 项 | 结果 |
|---|---|
| 容器 | 10 个全部 healthy（6 应用 + nginx + pg/redis/chroma） |
| 启动时间 | 首次 `up` 约 20s（镜像已构建） |
| 迁移 | `upgrade head` / `downgrade base` / 再 upgrade 均成功 |
| 单元测试 | 10 passed（M1 历史基线，非当前总数） |
| 冒烟 | 10 项全 PASS（注册/登录/me/跨租户 404/查单/物流/chaos 503→200/路由） |
| 内存占用 | 应用服务各约 54–59MiB，pg 28MiB，nginx 8MiB，总计约 **330MiB** |
| 预算对照 | 设计预算 3.2GB，实际 0.33GB（模型与 embedding 尚未加载） |

### M1 范围内的简化

- 单镜像多入口（`APP_MODE`），按服务拆镜像留到 M3
- 无 TLS，Nginx 仅 HTTP
- 网关只做认证，路由由 Nginx 前缀分发；聚合在 M2–M3 演进
- worker 未启用（随 M2 的 outbox 一起加）
