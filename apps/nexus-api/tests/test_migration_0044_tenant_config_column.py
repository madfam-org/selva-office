"""Migration 0044 brings a drifted ``tenant_configs`` column name in line with the model.

Databases that applied migration 0015 before its column was renamed kept
``phyne_tenant_id``; the model reads ``phynd_tenant_id``. 0044 renames the
column when (and only when) the old name is present.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from nexus_api.models import TenantConfig

_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_upgrade(engine: sa.Engine) -> None:
    m = _load("0044_rename_phyne_tenant_id_column.py")
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            m.upgrade()


def _create_table(engine: sa.Engine, column: str) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(f"CREATE TABLE tenant_configs (id TEXT PRIMARY KEY, {column} TEXT)"))


def _columns(engine: sa.Engine) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns("tenant_configs")}


def test_chain_links_0044_after_0043() -> None:
    m = _load("0044_rename_phyne_tenant_id_column.py")
    assert m.revision == "0044"
    assert m.down_revision == "0043"


def test_target_name_is_the_model_column() -> None:
    m = _load("0044_rename_phyne_tenant_id_column.py")
    assert m._NEW_COLUMN in TenantConfig.__table__.columns
    assert m._OLD_COLUMN not in TenantConfig.__table__.columns


def test_renames_the_old_column_and_keeps_its_values() -> None:
    engine = sa.create_engine("sqlite://")
    _create_table(engine, "phyne_tenant_id")
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO tenant_configs VALUES ('t1', 'crm-1')"))

    _run_upgrade(engine)

    assert "phynd_tenant_id" in _columns(engine)
    assert "phyne_tenant_id" not in _columns(engine)
    with engine.connect() as conn:
        value = conn.execute(sa.text("SELECT phynd_tenant_id FROM tenant_configs")).scalar_one()
    assert value == "crm-1"

    # Re-running is a no-op.
    _run_upgrade(engine)
    assert "phynd_tenant_id" in _columns(engine)


def test_leaves_a_database_already_on_the_new_name_untouched() -> None:
    engine = sa.create_engine("sqlite://")
    _create_table(engine, "phynd_tenant_id")

    _run_upgrade(engine)

    assert _columns(engine) == {"id", "phynd_tenant_id"}


def test_does_nothing_without_the_table() -> None:
    engine = sa.create_engine("sqlite://")
    _run_upgrade(engine)
    assert "tenant_configs" not in sa.inspect(engine).get_table_names()
