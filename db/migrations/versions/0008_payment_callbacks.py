"""支付回调幂等与乱序：refunds.callback_version + payment_callbacks 去重表。"""
from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE refunds ADD COLUMN IF NOT EXISTS callback_version int NOT NULL DEFAULT 0")
    op.execute("""
    CREATE TABLE IF NOT EXISTS payment_callbacks (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id   uuid NOT NULL REFERENCES tenants(id),
        event_id    text NOT NULL,
        refund_id   uuid NOT NULL REFERENCES refunds(id),
        version     int  NOT NULL,
        status      text NOT NULL,
        created_at  timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, event_id)
    )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_payment_callbacks_refund ON payment_callbacks(refund_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS payment_callbacks")
    op.execute("ALTER TABLE refunds DROP COLUMN IF EXISTS callback_version")
