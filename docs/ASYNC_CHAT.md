# chat 异步化（CHAT_ASYNC）

默认 `CHAT_ASYNC=0`，同步路径行为不变。设为 1 后：

```bash
CHAT_ASYNC=1 docker compose -f deploy/compose.yml up -d chat worker
```

提交：

```bash
curl -s -X POST http://127.0.0.1:8080/v1/chat/messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-1" \
  -d '{"text":"七天无理由怎么算？"}'
# 202 {"job_id":"...","status":"PENDING","conversation_id":"..."}
```

查状态：

```bash
curl -s http://127.0.0.1:8080/v1/chat/jobs/<job_id> -H "Authorization: Bearer $TOKEN"
```

worker 每 0.5 秒抢一次 PENDING，原子 SQL：

```sql
UPDATE chat_jobs SET status='RUNNING', attempt=attempt+1, started_at=now()
WHERE id = (SELECT id FROM chat_jobs WHERE status='PENDING'
            ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
  AND status='PENDING'
RETURNING ...
```

reaper 每 60 秒把 `RUNNING` 超过 180 秒的任务转 FAILED，并写一条兜底 assistant 消息。

## 边界

- 前端未改；202 需要客户端轮询 job 或订阅 stream。
- job 的 user_message_id 指向第一条用户消息；同 key 重放不会新建 job。
- 失败重投：第 1 次 2 秒、第 2 次 4 秒，第 3 次进死信；reaper 的超时兜底是独立路径。
- 没有 job 分片/优先级/取消接口。
