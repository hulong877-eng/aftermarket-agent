"""会话转人工字段。

Revision ID: 0005
Revises: 0004
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS mode text NOT NULL DEFAULT 'bot'")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS assigned_to uuid REFERENCES users(id)")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS handoff_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS handoff_at")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS assigned_to")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS mode")
