"""补授权：ticket 读取审批阈值需要 tenant_settings。

Revision ID: 0011
Revises: 0010
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT ON tenant_settings TO app_rw")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON tenant_settings FROM app_rw")
