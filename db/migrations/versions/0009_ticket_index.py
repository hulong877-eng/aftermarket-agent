"""工单查询索引：tenant_id + status + created_at desc。"""
from __future__ import annotations

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE INDEX IF NOT EXISTS idx_tickets_tenant_status_created
    ON tickets (tenant_id, status, created_at DESC)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_tickets_tenant_status_created")
