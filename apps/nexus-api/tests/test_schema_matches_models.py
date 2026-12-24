"""A database built by ``alembic upgrade head`` has what the models expect.

The other tests build SQLite from ``Base.metadata``, so a table no migration
creates, or an enum the database spells differently, passes them and fails in
production. This runs every migration on an empty Postgres and compares the
tables, the column names and the native enum labels with the models, and checks
that every table with an ``org_id`` column keeps organizations apart.

It runs when ``SELVA_RLS_TEST_DATABASE_URL`` names a server reachable as a
superuser (migration 0028 needs BYPASSRLS; CI's test-nexus-api job sets it). It
creates its own database and drops it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import nexus_api.models  # noqa: F401 -- registers every table on Base.metadata
from nexus_api.database import Base

_NEXUS_API = Path(__file__).resolve().parents[1]
_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")
# Migration 0028 creates this role, and roles outlive the database.
_MIGRATION_ROLE = "app_admin"
# Tables with an ``org_id`` column and no row-level security. A new table does
# not belong here: give it a policy in the migration that creates it, as 0036
# does.
_WITHOUT_ROW_SECURITY = {
    "schedules": "the worker reads every organization's rows in one pass (0047)",
    "scheduled_actions": "the worker reads every organization's rows in one pass (0047)",
    "swarm_task_outbox": "the worker publishes every organization's rows in one pass",
    "agent_hours_ledger": "0040 added no policy; its one reader filters by org_id",
}


def _native_enum(column_type: Any) -> tuple[str | None, list[str]] | None:
    """(type name, labels) of a native Postgres enum; ``None`` for anything else."""
    if isinstance(column_type, sa.Enum) and column_type.native_enum:
        return column_type.name, list(column_type.enums)
    return None


def _differences(conn: sa.Connection) -> list[str]:
    inspector = sa.inspect(conn)
    migrated = set(inspector.get_table_names())
    found: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name not in migrated:
            found.append(f"{table.name}: no migration creates this table")
            continue
        columns = {c["name"]: c["type"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            where = f"{table.name}.{column.name}"
            if column.name not in columns:
                found.append(f"{where}: no migration creates this column")
                continue
            model, database = _native_enum(column.type), _native_enum(columns[column.name])
            if model != database:
                found.append(f"{where}: the model writes enum {model}, the database has {database}")
    return found


def _row_security_problems(conn: sa.Connection) -> list[str]:
    protected = set(
        conn.scalars(
            sa.text(
                "SELECT c.relname FROM pg_class c"
                " WHERE c.relrowsecurity AND c.relforcerowsecurity"
                " AND EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid)"
            )
        )
    )
    scoped = {t.name for t in Base.metadata.sorted_tables if "org_id" in t.columns}
    missing = scoped - protected - _WITHOUT_ROW_SECURITY.keys()
    stale = _WITHOUT_ROW_SECURITY.keys() - (scoped - protected)
    return [f"{name}: org_id without forced row-level security" for name in sorted(missing)] + [
        f"{name}: remove it from _WITHOUT_ROW_SECURITY" for name in sorted(stale)
    ]


@pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")
async def test_migrations_build_the_schema_the_models_expect() -> None:
    base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    name = f"schema_{uuid.uuid4().hex[:12]}"
    url = base.set(database=name)
    role_exists = sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role")
    server = create_async_engine(base, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    async with server.connect() as conn:
        role_was_there = await conn.scalar(role_exists, {"role": _MIGRATION_ROLE})
        await conn.execute(sa.text(f"CREATE DATABASE {name}"))
    try:
        upgrade = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=_NEXUS_API,
            env={
                **os.environ,
                "ENVIRONMENT": "development",
                "DATABASE_URL": url.render_as_string(hide_password=False),
            },
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert upgrade.returncode == 0, upgrade.stderr[-4000:]

        migrated = create_async_engine(url, poolclass=NullPool)
        async with migrated.connect() as conn:
            differences = await conn.run_sync(_differences)
            differences += await conn.run_sync(_row_security_problems)
        await migrated.dispose()
        assert not differences, "\n".join(differences)
    finally:
        async with server.connect() as conn:
            await conn.execute(sa.text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            if not role_was_there:
                await conn.execute(sa.text(f"DROP ROLE IF EXISTS {_MIGRATION_ROLE}"))
        await server.dispose()
