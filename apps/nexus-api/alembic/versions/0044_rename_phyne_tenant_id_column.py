"""Rename tenant_configs.phyne_tenant_id to phynd_tenant_id where it lingers.

Migration 0015 first created the CRM tenant column as ``phyne_tenant_id``. A
later rename changed the column in 0015 itself and in the ORM model, but added
no migration, so a database that had already applied 0015 kept the old name.
On such a database every ORM read of ``TenantConfig`` selects a column that
does not exist and fails.

This renames the column when the old name is present and the new one is not.
Databases created from the current 0015 already have ``phynd_tenant_id`` and
are left untouched, so the migration is safe to run anywhere and to re-run.

Downgrade is a no-op: the current 0015 creates ``phynd_tenant_id``, so that
name is correct at every revision from 0015 on.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

_TABLE = "tenant_configs"
_OLD_COLUMN = "phyne_tenant_id"
_NEW_COLUMN = "phynd_tenant_id"


def _columns(table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return None
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    columns = _columns(_TABLE)
    if columns is None:
        return
    if _OLD_COLUMN in columns and _NEW_COLUMN not in columns:
        op.alter_column(_TABLE, _OLD_COLUMN, new_column_name=_NEW_COLUMN)


def downgrade() -> None:
    """No-op: ``phynd_tenant_id`` is the name 0015 creates today."""
