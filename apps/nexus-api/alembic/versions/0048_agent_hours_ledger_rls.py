"""Keep organizations apart in ``agent_hours_ledger``.

Migration 0040 created the table without row-level security. This adds the
strict, FORCEd policy the other tenant tables have (0028, 0036, 0043): a
session reads and writes the rows of the organization it was opened for, and
``platform`` reads and writes all of them.

Its writer (``services/agent_hours.py``) runs in the session that has just read
the task, and ``swarm_tasks`` has the same policy, so a session that can
complete a task can also record its hours.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

_TABLE = "agent_hours_ledger"
_POLICY = f"tenant_isolation_{_TABLE}"
_PLATFORM_BYPASS_MARKER = "platform"
_SAME_ORGANIZATION = (
    f"current_setting('app.current_org_id', true) = '{_PLATFORM_BYPASS_MARKER}'"
    " OR org_id = current_setting('app.current_org_id', true)"
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"DROP POLICY IF EXISTS {_POLICY} ON {_TABLE}"))
    op.execute(
        sa.text(
            f"CREATE POLICY {_POLICY} ON {_TABLE} FOR ALL"
            f" USING ({_SAME_ORGANIZATION}) WITH CHECK ({_SAME_ORGANIZATION})"
        )
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"DROP POLICY IF EXISTS {_POLICY} ON {_TABLE}"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} NO FORCE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} DISABLE ROW LEVEL SECURITY"))
