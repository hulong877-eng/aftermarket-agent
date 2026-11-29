"""RLS 扩展：订单/物流纳入兜底，并收紧 app_rw 的表权限。

Revision ID: 0010
Revises: 0009
"""
from __future__ import annotations

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

RLS_TABLES = ("orders", "shipments")

APP_RW_TABLES = (
    "tickets",
    "ticket_events",
    "approvals",
    "refunds",
    "orders",
    "shipments",
    "idempotency_keys",
    "outbox",
    "business_audit",
    "reconciliation_issues",
    "payment_callbacks",
)

APP_RW_SEQUENCES = (
    "ticket_events_id_seq",
    "business_audit_id_seq",
    "reconciliation_issues_id_seq",
    "outbox_id_seq",
)


def upgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING "
            "(tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
            "WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        )

    # 最小权限：app_rw 只保留资金链路相关表
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM app_rw")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM app_rw")
    tables = ", ".join(APP_RW_TABLES)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO app_rw")
    sequences = ", ".join(APP_RW_SEQUENCES)
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE {sequences} TO app_rw")


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_rw")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw")
