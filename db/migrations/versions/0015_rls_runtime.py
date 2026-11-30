"""运行时 RLS：app_rw 承接请求路径，owner 只给系统任务。

Revision ID: 0015
Revises: 0014
"""
from __future__ import annotations

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

RLS_TABLES = ("tickets", "approvals", "refunds", "orders", "shipments", "payment_callbacks")

# Step 1 合并进程后，请求路径会碰到的表；补 app_rw 的最小 CRUD 权限。
NEW_GRANTS = (
    "users",
    "user_credentials",
    "tenants",
    "auth_audit",
    "conversations",
    "messages",
    "conversation_states",
    "chat_jobs",
    "documents",
    "chunks",
    "ingest_jobs",
    "tenant_settings",
)

NEW_SEQUENCES = ("auth_audit_id_seq", "messages_id_seq", "chunks_id_seq")


def upgrade() -> None:
    tables = ", ".join(NEW_GRANTS)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO app_rw")
    seqs = ", ".join(NEW_SEQUENCES)
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE {seqs} TO app_rw")

    # 系统任务（worker/reaper/publisher/seed/migrate）继续用 owner。
    # 让 owner 绕过 RLS，同时 FORCE 让 app_rw 即使误用 owner 之外的路径也受策略约束。
    op.execute("ALTER ROLE app BYPASSRLS")

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING "
            "(tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) "
            "WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        )


def downgrade() -> None:
    for table in ("tickets", "approvals", "refunds", "orders", "shipments"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON payment_callbacks")
    op.execute("ALTER TABLE payment_callbacks DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER ROLE app NOBYPASSRLS")

    seqs = ", ".join(NEW_SEQUENCES)
    op.execute(f"REVOKE USAGE, SELECT ON SEQUENCE {seqs} FROM app_rw")
    tables = ", ".join(NEW_GRANTS)
    op.execute(f"REVOKE ALL ON {tables} FROM app_rw")
