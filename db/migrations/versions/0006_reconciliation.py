"""补齐 reconciliation_issues。

Revision ID: 0006
Revises: 0005
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS reconciliation_issues (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL,
            type text NOT NULL,
            ref text NOT NULL,
            detail jsonb,
            status text NOT NULL DEFAULT 'OPEN',
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS reconciliation_issues")
