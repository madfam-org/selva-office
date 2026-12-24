"""Add the organization and the approval to ``schedules``.

``org_id`` moves from the payload to a column that the API fills from the
caller's token. ``hitl_status`` uses the same values as
``scheduled_actions.hitl_status``: a schedule starts ``pending`` and the worker
only runs ``approved`` ones. ``hitl_decided_by`` and ``hitl_decided_at`` record
the last decision.

``org_id`` defaults to an empty string, which belongs to no organization, so a
row written without one never runs.

Queued posts without an approval state become ``pending``, so they appear for
approval: the worker sends approved rows only.

Like ``scheduled_actions``, the table has no row-level security: the worker
reads the rows of every organization in one pass.

Existence-guarded like the other migrations, so a re-run is a no-op.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

_TABLE = "schedules"
_ORG_INDEX = "ix_schedules_org_id"


def _new_columns() -> list[sa.Column]:
    return [
        sa.Column("org_id", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("hitl_status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("hitl_decided_by", sa.String(length=255), nullable=True),
        sa.Column("hitl_decided_at", sa.DateTime(timezone=True), nullable=True),
    ]


def _existing_columns() -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def _has_org_index() -> bool:
    return _ORG_INDEX in {ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes(_TABLE)}


def upgrade() -> None:
    existing = _existing_columns()
    for column in _new_columns():
        if column.name not in existing:
            op.add_column(_TABLE, column)
    if not _has_org_index():
        op.create_index(_ORG_INDEX, _TABLE, ["org_id"])

    if "scheduled_actions" in sa.inspect(op.get_bind()).get_table_names():
        op.execute(
            sa.text(
                "UPDATE scheduled_actions SET hitl_status = 'pending' "
                "WHERE hitl_status IS NULL AND status = 'pending'"
            )
        )


def downgrade() -> None:
    if _has_org_index():
        op.drop_index(_ORG_INDEX, table_name=_TABLE)
    existing = _existing_columns()
    for column in reversed(_new_columns()):
        if column.name in existing:
            op.drop_column(_TABLE, column.name)
