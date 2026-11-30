# 部署与边界

## 拓扑

单一 compose：`deploy/compose.yml`。

```text
app（单进程，挂全部模块）
worker（异步任务）
postgres
redis
chroma
nginx（8080 入口）
prometheus（9090，仅本机）
grafana（3000，仅本机）
migrate（一次性，不计入常驻）
```

常驻 8 个容器；`app` 的 PID 1 是 uvicorn，不再有 gateway/chat/agent/ticket/order/knowledge 独立进程。

## 连接数

`app` 有两个池：owner 和 `app_rw`，各 `pool_size=5 + max_overflow=5`，最多 20 条。`worker` 同样两个池，最多 20 条；Postgres `max_connections=200`。

## 停机

`app`/`worker` 的 `stop_grace_period=30s`；worker `drain()` 最多等 25 秒，让在跑 job 落 DONE。

## 不再有多副本

多副本相关脚本和旧 nginx 路由已删除。
单进程部署没有入口多副本、没有 worker consumer group 分摊，也不宣称高可用或滚动更新。

## 不能说的

- 不宣称“生产级水平扩展”或“高可用”；这是单机单进程部署。
- 不宣称已跑通全部验证；以 `docs/VERIFY_RUNBOOK.md` 和实际输出为准。
- 不提供 K8s 清单；未验证的配置不进仓库。
