"""初始结构：直接执行 db/schema.sql，保证单一事实来源。

Revision ID: 0001
"""
import re
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = Path(__file__).resolve().parents[3] / "db" / "schema.sql"


def _statements(sql: str) -> list[str]:
    """asyncpg 不支持一次执行多条语句，按分号拆分。"""
    parts = re.split(r";\s*\n", sql)
    out = []
    for part in parts:
        lines = [ln for ln in part.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if stmt:
            out.append(stmt)
    return out


def upgrade() -> None:
    for stmt in _statements(SCHEMA.read_text(encoding="utf-8")):
        op.execute(stmt)


def downgrade() -> None:
    # 逐表删除，保留 alembic_version，避免 alembic 后续 DELETE 失败导致事务回滚
    op.execute(
        """
        DO $$
        DECLARE r record;
        BEGIN
            FOR r IN
                SELECT tablename FROM pg_tables
                WHERE schemaname = 'public' AND tablename <> 'alembic_version'
            LOOP
                EXECUTE 'DROP TABLE IF EXISTS ' || quote_ident(r.tablename) || ' CASCADE';
            END LOOP;
        END $$;
        """
    )
