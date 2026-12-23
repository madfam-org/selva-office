"""Add ``schedules``, the recurring templates behind ``scheduled_actions``.

The ``Schedule`` model and its API have existed since April 2026, and the
worker's ``schedule_materializer`` reads the table every minute, but no
migration ever created it (migration 0031 describes it as "0001-era"; it is
not in 0001 or any other revision). Every tick failed with
``relation "schedules" does not exist``.

``action`` is a plain VARCHAR holding the ``ScheduledAction`` *value*
(``"social_post"``), like ``scheduled_actions.action_type``: the materializer
filters on that value in raw SQL, and a new action never needs an
``ALTER TYPE``.

The table is scoped by ``user_id`` and has no ``org_id`` column, so it carries
no tenant RLS policy (migration 0025 lists it among the exceptions).

Existence-guarded like the other migrations, so a re-run is a no-op.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-23
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

_TABLE = "schedules"
_USER_INDEX = "ix_schedules_user_id"
_APP_ROLES = ("selva", "selva_app")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _role_exists(role: str) -> bool:
    result = op.get_bind().execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
        {"role": role},
    )
    return bool(result.scalar())


def upgrade() -> None:
    if _has_table(_TABLE):
        return

    is_postgres = _is_postgres()
    json_type: Any = JSONB() if is_postgres else sa.JSON()

    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("cron_expr", sa.String(length=100), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("payload", json_type, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()" if is_postgres else "CURRENT_TIMESTAMP"),
        ),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(_USER_INDEX, _TABLE, ["user_id"])

    if is_postgres:
        for role in _APP_ROLES:
            if _role_exists(role):
                op.execute(
                    sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {_TABLE} TO {role}")
                )


def downgrade() -> None:
    if _has_table(_TABLE):
        op.drop_table(_TABLE)
