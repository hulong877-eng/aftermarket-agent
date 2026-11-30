# 多副本与编排边界

## 一句话

主 compose 保持单副本；`deploy/compose.scale.yml` 只用于本地/面试演示。
`order` 不扩：它把 `127.0.0.1:18001:8000` 发布到宿主机，多副本会争抢同一个 host 端口。

## 启动

```bash
docker compose -f deploy/compose.yml -f deploy/compose.scale.yml up -d --build
docker compose -f deploy/compose.yml -f deploy/compose.scale.yml restart nginx
python scripts/check_replicas.py
```

nginx 在启动时解析 `chat`/`agent` 的 A 记录；**先起副本，再重启 nginx**，否则只拿到旧 IP。
静态 upstream 有 keepalive 连接复用；动态 `resolver` 免重启但 `proxy_pass` 变量会丢 keepalive，这是取舍。

## 连接数

每进程 `pool_size=5 + max_overflow=5 = 10`。默认 7 个应用进程约 70 条；加 3 个副本约 100 条。
override 把 Postgres `max_connections` 提到 200；生产应该按“服务数 × 副本数 × 10”算，并考虑 PgBouncer。

## 证据

- 入口：`X-Instance` 响应头由 `shared/obs.py` 写入，`scripts/check_replicas.py` 统计 30 次 GET 的分布
- 内部：`GET /internal/agent/whoami` 返回容器 hostname，统计 agent 副本分布
- worker：不靠 LB，靠 Redis Streams consumer group；`XINFO CONSUMERS stream:events worker` 应看到 2 个 consumer
- DB：`pg_stat_activity` / `max_connections`

## 会话并发

`conversation_states` 的 `save_state` 现在带 `expected_version`：

```sql
UPDATE ... WHERE conversation_states.version = :v
```

两个 agent 副本同时处理同一会话时，输家 `rowcount=0`，返回 409，不会后写覆盖。
这是单机 Compose 里能做的最小乐观锁。

## SSE 为什么不需粘性会话

SSE 是 `after=seq` 的**消息回放**，任何副本都能从 Postgres 读同一批消息，不依赖内存订阅状态。
所以入口多副本不需要 sticky session。

## Compose vs K8s

| 概念 | Compose | K8s |
|---|---|---|
| 副本数 | `--scale` | `Deployment.spec.replicas` |
| 服务发现 | Docker DNS + 服务名 | `Service` + CoreDNS |
| 负载均衡 | nginx upstream / DNS 轮询 | kube-proxy |
| 健康检查 | `healthcheck` | readiness/livenessProbe |
| 滚动更新 | 手动 `rolling_restart.sh` | `maxSurge` / `maxUnavailable` |
| 资源 | `mem_limit` / `cpus` | requests/limits |
| 自动扩缩 | 无 | HPA |
| 配置 | `env_file` | ConfigMap/Secret |

清单没有写。没在集群里跑过的东西，写了也只是纸面配置。

## worker

`chat_loop` 只在 `CHAT_ASYNC=1` 时启动；`reaper` 始终启动，否则关掉异步后 RUNNING 的 job 永远不会被回收。

## 不能说的

- 不宣称“生产级水平扩展”；只做单机多副本验证。
- 不宣称 `order` 可扩；它当前受宿主机端口限制。
- 不宣称滚动更新零停机；脚本是手动模拟。
- 不提供 K8s 清单；未验证的配置不进仓库。
- 不宣称已跑通五条验证；它们写在 `docs/VERIFY_RUNBOOK.md` 里，跑完才算数。

## 上 K8s 时，代码要改什么

1. **探针**：readiness 打 `/readyz`（DB/Redis 可用），liveness 保留 `/healthz`；不要把 order/agent 这些下游放进 readiness，否则下游抖动会把本服务摘流量。
2. **停机**：`terminationGracePeriodSeconds: 30` + `preStop: sleep 5`；worker 的 `drain()` 最多等 25 秒，让在跑 job 落 DONE，避免卡 RUNNING 等 reaper。
3. **HPA 指标**：用 `chat_jobs_pending`（队列长度）而不是 CPU；CPU 对 IO/LLM 等待不敏感。
4. **外部依赖**：Postgres/Redis/Chroma 不放 Pod 里；用托管实例或独立 StatefulSet，连接数按副本数 × pool 计算。
5. **配置**：`env_file` → ConfigMap/Secret；`APP_MODE` 必须显式写，否则 Dockerfile 默认 `all` 会挂全部路由。
6. **入口**：chat/agent 用 Service；worker 不要 Service，消费者组自己分摊。

**没在 kind 上跑过**：单节点 kind 证明不了调度、HPA、跨节点故障转移，所以这里只给清单和映射，不宣称“已上 K8s”。
