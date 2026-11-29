"""已有 chat_jobs 表补 ON DELETE CASCADE。"""
from __future__ import annotations

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE chat_jobs DROP CONSTRAINT IF EXISTS chat_jobs_conversation_id_fkey")
    op.execute(
        "ALTER TABLE chat_jobs ADD CONSTRAINT chat_jobs_conversation_id_fkey "
        "FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE chat_jobs DROP CONSTRAINT IF EXISTS chat_jobs_conversation_id_fkey")
    op.execute(
        "ALTER TABLE chat_jobs ADD CONSTRAINT chat_jobs_conversation_id_fkey "
        "FOREIGN KEY (conversation_id) REFERENCES conversations(id)"
    )
