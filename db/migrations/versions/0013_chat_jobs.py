"""chat 异步任务表。"""
from __future__ import annotations

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS chat_jobs (
        id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id       uuid NOT NULL REFERENCES tenants(id),
        conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        user_message_id bigint,
        idempotency_key text NOT NULL,
        status          text NOT NULL DEFAULT 'PENDING',
        attempt         int  NOT NULL DEFAULT 0,
        error           text,
        result_message_id bigint,
        created_at      timestamptz NOT NULL DEFAULT now(),
        updated_at      timestamptz NOT NULL DEFAULT now(),
        started_at      timestamptz,
        finished_at     timestamptz,
        UNIQUE (tenant_id, idempotency_key)
    )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_chat_jobs_status_created "
               "ON chat_jobs(status, created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS chat_jobs")
