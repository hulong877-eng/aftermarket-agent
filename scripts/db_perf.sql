-- 数据层性能复跑脚本（PostgreSQL 16）
-- 用法：
--   docker exec -i aftermarket-postgres-1 psql -U app -d aftermarket < scripts/db_perf.sql
-- 说明：使用临时表，不修改业务表；仅在当前会话内有效。

\timing on

DROP TABLE IF EXISTS perf_tickets;
CREATE TEMP TABLE perf_tickets (
    id         serial PRIMARY KEY,
    tenant_id  uuid NOT NULL,
    status     text NOT NULL,
    created_at timestamptz NOT NULL
);

INSERT INTO perf_tickets (tenant_id, status, created_at)
SELECT (SELECT id FROM tenants LIMIT 1), 'REFUNDED', now() - (g || ' seconds')::interval
FROM generate_series(1, 100000) g;

CREATE INDEX perf_tickets_idx ON perf_tickets (tenant_id, status, created_at DESC);
ANALYZE perf_tickets;

\echo '=== A) 无索引：取最新 20 条 ==='
SET enable_indexscan = off;
SET enable_bitmapscan = off;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM perf_tickets
WHERE tenant_id = (SELECT id FROM tenants LIMIT 1) AND status = 'REFUNDED'
ORDER BY created_at DESC LIMIT 20;
RESET enable_indexscan;
RESET enable_bitmapscan;

\echo '=== B) 有索引：取最新 20 条 ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM perf_tickets
WHERE tenant_id = (SELECT id FROM tenants LIMIT 1) AND status = 'REFUNDED'
ORDER BY created_at DESC LIMIT 20;

\echo '=== C) 深分页 OFFSET 50000 ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM perf_tickets
WHERE tenant_id = (SELECT id FROM tenants LIMIT 1) AND status = 'REFUNDED'
ORDER BY created_at DESC OFFSET 50000 LIMIT 20;

\echo '=== D) keyset（游标由客户端持有） ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM perf_tickets
WHERE tenant_id = (SELECT id FROM tenants LIMIT 1) AND status = 'REFUNDED'
  AND created_at < now() - interval '50000 seconds'
ORDER BY created_at DESC LIMIT 20;

\echo '=== E) 清理 ==='
DROP TABLE IF EXISTS perf_tickets;
