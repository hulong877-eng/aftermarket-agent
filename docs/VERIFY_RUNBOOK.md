# 验证手册（起栈后执行）

这五条都需要真实容器和等待时间，不在 `tests/unit` 里跑。

### 1. readiness：DB 挂了 /readyz 503，恢复后 200

前置：栈已启动，`/readyz` 当前 200；有 `docker compose` 权限。

命令：

```bash
./scripts/verify_readyz.sh
```

等价手动：

```bash
docker compose --project-directory . -f deploy/compose.yml pause postgres
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/readyz   # 503
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/healthz  # 200
docker compose --project-directory . -f deploy/compose.yml unpause postgres
```

预期：paused 时 `/readyz` 返回 503 且 `checks.db=fail`；`/healthz` 始终 200；unpause 后 `/readyz` 恢复 200。

失败时看：`docker compose logs gateway --tail=50`、`docker compose ps postgres`；确认 `/readyz` 不是被 nginx 缓存。

### 2. 优雅停机：stop worker 后 job 仍能落 DONE

前置：`CHAT_ASYNC=1`，worker 正常；导出消费者 token。

```bash
export TOKEN='<登录 /v1/auth/login 得到的 access_token>'
./scripts/verify_shutdown.sh
```

预期：`stop worker` 后 5 秒 job 仍是 `PENDING`；`start worker` 后 20 秒内变 `DONE`；worker 日志出现：

```text
draining: N tasks
drained, remaining=0
```

失败时看：`docker compose logs worker --tail=100`；确认 `stop_grace_period=30s` 和 `drain()` 没被 SIGKILL 提前打断。

### 3. reaper 去重：2 个 worker，只写一条兜底消息

前置：`CHAT_ASYNC=1`，worker 至少 2 个，数据库可 `exec`。

```bash
export TOKEN='<token>'
python scripts/ci_reaper_dup.py
```

脚本会把 job 置 `RUNNING`、`started_at` 回拨 200 秒，等 75 秒（reaper 60 秒一轮），然后断言：

```text
status=FAILED error=timeout fallback=1
REAPER_DUP PASS
```

预期：`status=FAILED`、`error=timeout`、兜底 assistant 消息恰好 1 条。

失败时看：`docker compose logs worker | grep "reaped"`；若 `fallback=2`，说明 `run_turn` 与 reaper 都写了消息，去重逻辑没生效。

### 4. 多副本分布：入口/内部各至少 2 个实例

前置：本机可以 `docker compose`；`.env` 有 `INTERNAL_TOKEN`。

```bash
./scripts/scale_up.sh
python scripts/check_replicas.py
```

预期输出形如：

```text
entry_lb: {'chat-1a2b': 16, 'chat-9f3c': 14}
internal_lb: {'agent-2c3d': 15, 'agent-7e8f': 15}
worker_consumers: 2
db_connections: 88/200
distribution PASS
```

失败时看：`docker compose ps` 是否真有 2 个副本；`restart nginx` 后是否重新解析了 chat/agent 的 A 记录；`XINFO CONSUMERS stream:events worker` 是否有 2 个 consumer。

### 5. 重投间隔：2 秒、4 秒，第 3 次死信

前置：worker 正常，`DEMO_MODE=1`，admin token 可用。

命令：

```bash
# 让 order 持续 503，触发 refund.requested 失败
curl -s -X POST http://127.0.0.1:18001/admin/chaos \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"mode":"error","duration":120}'

# 制造一张退款工单，观察 worker 重投
docker compose --project-directory . -f deploy/compose.yml logs -f worker | grep -E "failed \(attempt|dead letter"
```

预期：日志出现 `attempt 1`、`attempt 2`，两次 `XADD` 间隔约 2 秒、4 秒；`attempt 3` 直接进死信，不再重投。

失败时看：`redis-cli ZRANGE delayed:events 0 -1 WITHSCORES` 是否还有积压；`docker compose logs worker` 是否有 `delayed payload` 异常。

## 跑完这五条之后

- 在 `README.md` 的验收区贴真实输出（不要贴预期值）
- `git tag -a v1.0.0 -m "P1 frozen: 多租户售后 Agent 平台"`
- 五条中任何一条没跑，就不要在面试里说“已验证”
