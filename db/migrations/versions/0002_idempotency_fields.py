"""补齐 idempotency_keys 字段（0001 早期版本遗漏）。

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE idempotency_keys ADD COLUMN IF NOT EXISTS request_hash text NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE idempotency_keys ADD COLUMN IF NOT EXISTS status_code int NOT NULL DEFAULT 200")
    op.execute("ALTER TABLE idempotency_keys ADD COLUMN IF NOT EXISTS resource_id text")


def downgrade() -> None:
    op.execute("ALTER TABLE idempotency_keys DROP COLUMN IF EXISTS resource_id")
    op.execute("ALTER TABLE idempotency_keys DROP COLUMN IF EXISTS status_code")
    op.execute("ALTER TABLE idempotency_keys DROP COLUMN IF EXISTS request_hash")
