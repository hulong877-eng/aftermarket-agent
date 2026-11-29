# 数据层证据：索引与深分页

> 环境：本机 Docker Desktop / PostgreSQL 16，单机、无并发。
> 数据：`perf_tickets` 临时表 10 万行，`tenant_id + status + created_at`。
> 结论只在这个数据规模和查询模式下成立。

## 1. 索引前后

查询：

```sql
SELECT id, created_at FROM perf_tickets
WHERE tenant_id = :t AND status = 'REFUNDED'
ORDER BY created_at DESC
LIMIT 20;
```

| 场景 | 执行计划 | 执行时间 |
|---|---|---|
| 关闭 index/bitmap scan | `Seq Scan` + `Sort`，扫描 100,000 行 | **38.511 ms** |
| 使用 `(tenant_id, status, created_at DESC)` 索引 | `Index Scan`，只取 20 行 | **0.140 ms** |

索引定义：

```sql
CREATE INDEX idx_tickets_tenant_status_created
ON tickets (tenant_id, status, created_at DESC);
```

为什么是这三列：工单列表的过滤条件是 `tenant_id`（必带）、`status`（可选）、排序是 `created_at DESC`；前缀匹配过滤，尾部匹配排序，避免额外 Sort。

边界：该索引主要优化“带 status”的列表查询；`status=None` 时只按 `tenant_id + created_at DESC` 排序，需要另评估 `(tenant_id, created_at DESC)` 索引，当前未创建。

## 1.1 复跑

```bash
docker exec -i aftermarket-postgres-1 psql -U app -d aftermarket < scripts/db_perf.sql
```

脚本会生成 10 万行临时表、跑四组 `EXPLAIN ANALYZE`，最后删除临时表。

## 2. 深分页

| 方式 | 扫描行数 | 执行时间 |
|---|---|---|
| `OFFSET 50000 LIMIT 20` | 50,020 行 | **12.401 ms** |
| keyset：`created_at < 游标 LIMIT 20` | 20 行 | **0.09 ms** |

`OFFSET` 的代价随页码线性增长；keyset 的代价与页码无关，但要求客户端持有上一页的 `created_at`。

## 3. 连接池口径

当前设置：

```python
pool_size=5, max_overflow=5
```

含义：每个进程最多 10 条连接。按 6 个应用服务 + worker 估算，理论上限约 70 条；Postgres 默认 `max_connections=100`，需要给迁移、监控、人工排查留余量。

多副本时不能直接按“副本数 × 10”拍脑袋，要先算：

```
总连接 = 服务数 × 副本数 × (pool_size + max_overflow)
```

超过 `max_connections` 的 70% 就要考虑加 PgBouncer 或降低池大小。

## 4. 没有做的

- 分区表：10 万行没有分区必要
- 死锁排查：没有并发写冲突场景
- 隔离级别：默认 Read Committed，当前业务没有跨行快照需求
