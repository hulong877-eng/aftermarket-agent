"""补齐 messages 的 sender_type/message_id/attachment_keys。

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS sender_type text NOT NULL DEFAULT 'user'")
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS message_id uuid NOT NULL DEFAULT gen_random_uuid()")
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS attachment_keys jsonb")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_msg_message_id ON messages(message_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_msg_message_id")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS attachment_keys")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS message_id")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS sender_type")
