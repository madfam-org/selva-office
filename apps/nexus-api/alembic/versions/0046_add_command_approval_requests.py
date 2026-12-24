"""Add ``command_approval_requests``, the log behind the command approval gate.

The ``CommandApprovalRequest`` model, its API and the writer in
``selva_tools.approval`` have existed since April 2026, but no migration ever
created the table. The writer logs a warning and carries on, so no request was
ever stored, and the API routes failed with
``relation "command_approval_requests" does not exist``.

``status`` is a plain VARCHAR holding the ``ApprovalStatus`` *value*
(``"pending"``), like ``schedules.action`` in 0045, so a new status never needs
an ``ALTER TYPE``.

The table is scoped by ``run_id`` and has no ``org_id`` column, so it carries
no tenant RLS policy (migration 0025 lists it among the exceptions).

Existence-guarded like the other migrations, so a re-run is a no-op.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

_TABLE = "command_approval_requests"
_RUN_INDEX = "ix_command_approval_requests_run_id"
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

    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("run_id", sa.String(length=255), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()" if is_postgres else "CURRENT_TIMESTAMP"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=255), nullable=True),
    )
    op.create_index(_RUN_INDEX, _TABLE, ["run_id"])

    if is_postgres:
        for role in _APP_ROLES:
            if _role_exists(role):
                op.execute(
                    sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {_TABLE} TO {role}")
                )


def downgrade() -> None:
    if _has_table(_TABLE):
        op.drop_table(_TABLE)
