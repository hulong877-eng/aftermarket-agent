"""补授权：order 的支付回调写 payment_callbacks 需要 INSERT。"""
from __future__ import annotations

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON payment_callbacks TO app_rw"
    )


def downgrade() -> None:
    op.execute("REVOKE ALL ON payment_callbacks FROM app_rw")
