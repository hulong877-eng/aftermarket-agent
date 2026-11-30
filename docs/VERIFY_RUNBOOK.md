# 验证手册（起栈后执行）

这五条都需要真实容器和等待时间，不在 `tests/unit` 里跑。

## 第 0 步：切换运行模式

readiness 和 retry 用同步模式；job survives、drain、reaper 需要异步模式。总控脚本会自动切，手动跑异步项前执行：

```bash
CHAT_ASYNC=1 docker compose -f deploy/compose.yml -f deploy/compose.scale.yml \
  up -d chat worker
docker compose -f deploy/compose.yml -f deploy/compose.scale.yml restart nginx
```

也可以直接跑总控，它按顺序切模式并生成报告：

```bash
./scripts/run_all_verifications.sh
```

### 1. readiness：DB 挂了 /readyz 503，恢复后 200

前置：栈已启动，`/readyz` 当前 200；nginx 已配置 `/readyz` 路由；有 `docker compose` 权限。

命令：

```bash
./scripts/verify_readyz.sh
```

脚本同时校验 body：200 必须含 `"status":"ready"`，503 必须含 `"status":"not_ready"`，避免返回 HTML 也假通过。

等价手动：

```bash
docker compose --project-directory . -f deploy/compose.yml pause postgres
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/readyz   # 503
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/healthz  # 200
docker compose --project-directory . -f deploy/compose.yml unpause postgres
```

预期：paused 时 `/readyz` 返回 503 且 `checks.db=fail`；`/healthz` 始终 200；unpause 后 `/readyz` 恢复 200。

失败时看：`docker compose logs gateway --tail=50`、`docker compose ps postgres`；确认 nginx 有 `location = /readyz`，不是落到前端 `location /`。

### 2a. 任务不丢：stop worker 后 job 仍能落 DONE

前置：`CHAT_ASYNC=1`，worker 正常；导出消费者 token。

```bash
export TOKEN='<登录 /v1/auth/login 得到的 access_token>'
./scripts/verify_job_survives.sh
```

预期：`stop worker` 后 5 秒 job 仍是 `PENDING`；`start worker` 后 20 秒内变 `DONE`。

失败时看：`docker compose logs worker --tail=100`；确认 job 没被提前 claim 成 RUNNING。

### 2b. 优雅停机：日志里出现 draining/drained

前置：`CHAT_ASYNC=1`，admin/demo 账号可用，chaos 接口可用。

```bash
./scripts/verify_drain.sh
```

脚本用 chaos `timeout` 让 order 卡 10 秒，提交 job 后 0.3 秒 `stop -t 30 worker`，然后 grep 日志：

```text
draining: N tasks
drained, remaining=0
```

预期：两条日志都出现。最多重试 3 次，因为 stop 和 claim 有时序竞争。

失败时看：`docker compose logs worker --tail=100`；确认 `stop_grace_period=30s`、Dockerfile `--timeout-graceful-shutdown 25`。

### 3. reaper 去重：2 个 worker，只写一条兜底消息

前置：`CHAT_ASYNC=1`，**先 `./scripts/scale_up.sh`**，worker 至少 2 个；数据库可 `exec`。

```bash
export TOKEN='<token>'
./scripts/scale_up.sh
python scripts/ci_reaper_dup.py
```

脚本会先检查 worker 数 >= 2，否则 exit 2；然后把 job 置 `RUNNING`、`started_at` 回拨 200 秒，等 75 秒，断言：

```text
status=FAILED error=timeout fallback=1 reaped=1
REAPER_DUP PASS
```

预期：`status=FAILED`、`error=timeout`、兜底 assistant 消息恰好 1 条、日志 `reaped` 恰好 1 次。

失败时看：`docker compose logs worker | grep "reaped"`；若 `fallback=2`，说明 `run_turn` 与 reaper 都写了消息。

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

失败时看：`docker compose ps` 是否真有 2 个副本；`restart nginx` 后是否重新解析 chat/agent 的 A 记录；`XINFO CONSUMERS stream:events worker` 是否有 2 个 consumer。

### 5. 重投间隔：2 秒、4 秒，第 3 次死信

前置：worker/order/ticket/gateway 正常，`DEMO_MODE=1`，admin/demo/boss 账号可用。

一键命令：

```bash
./scripts/verify_retry_backoff.sh
```

脚本按顺序执行：

1. 登录 demo / admin / boss，取 token
2. admin 造一张 899 元订单，拿 `order_no`
3. demo 用它建退款工单（金额 > 阈值 200，停在 `WAIT_APPROVAL`）
4. admin 开 chaos `error`（duration 120）
5. boss 审批通过，触发 `refund.requested`
6. 等 12 秒，抓 worker 日志
7. 断言 attempt 1/2/3 存在，间隔约 2s、4s，attempt 3 后 dead letter，没有 attempt 4
8. 退出时自动关 chaos

预期：

```text
RETRY_BACKOFF PASS gap1=2.0s gap2=4.0s dead=1
```

失败时看：`docker compose logs worker | grep -E "failed \\(attempt|dead letter"`；`redis-cli ZRANGE delayed:events 0 -1 WITHSCORES` 是否还有积压；先建单再开 chaos，顺序反了会 503。

## 跑完这五条之后

- 报告文件在 `docs/verification/runbook-*.log`
- 把 `PASS` 的真实输出贴到 `README.md` 的验收区，不要贴预期值
- 确认 `HEAD` 就是验证过的那个 commit，再执行：
  `git tag -f -a v1.0.0 -m "P1 frozen"`
- push 分支和 tag：
  `git push origin main && git push -f origin v1.0.0`
- 五条中任何一条没跑，就不要在面试里说“已验证”
