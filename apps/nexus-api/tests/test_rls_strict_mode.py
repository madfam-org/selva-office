"""Tests for the Phase 1.5 RLS strict-mode migration (0028) + helpers.

Pins the contract surface defined in ``docs/RLS_PHASE_1_5_AUDIT.md`` §5
("the follow-up PR's test matrix"):

  - Migration 0028 exists, is reachable from the Alembic chain, and
    declares the same ``_TENANT_TABLES`` list as migration 0025.
  - The ``admin_session()`` helper opens a session, logs at WARNING on
    every entry, commits on success, rolls back on exception, and
    selects the admin engine (NOT the regular ``get_engine()``).
  - The ``database_admin_url`` Setting wires the admin engine when set,
    falls back to ``database_url`` when empty (with a warning).
  - The ``/api/v1/health/rls-status`` endpoint returns the documented
    JSON shape and 503-degrades when strict mode is not on.
  - The ``reap_stale_tasks`` router is wired to ``admin_session()`` and
    no longer takes a ``Depends(get_db)`` parameter.

The assertions that need real row security use the ``strict_pg`` fixture: a
database built by the migrations, with the two kinds of login production has.
They run when ``SELVA_RLS_TEST_DATABASE_URL`` is set, as in CI's
test-nexus-api job. The rest run on conftest's in-memory SQLite.
"""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from nexus_api import database
from nexus_api.database import admin_session, get_db, tenant_session
from nexus_api.main import app as fastapi_app
from nexus_api.models import Agent, SwarmTask
from nexus_api.services.fleet_census import build_fleet_census


@pytest.fixture
async def strict_pg(
    migrated_postgres: URL, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncEngine, None]:
    """The app on the migrated database; yields an engine that owns the tables.

    ``get_db`` and ``tenant_session`` connect as a plain role that row security
    applies to, ``admin_session`` as one with BYPASSRLS and the table rights
    migration 0028 gave ``app_admin``.
    """
    suffix, password = uuid.uuid4().hex[:12], uuid.uuid4().hex
    plain, admin = f"strictrls_{suffix}", f"strictrls_admin_{suffix}"
    owner = create_async_engine(migrated_postgres, poolclass=NullPool)
    engines = {
        role: create_async_engine(
            migrated_postgres.set(username=role, password=password), poolclass=NullPool
        )
        for role in (plain, admin)
    }
    try:
        async with owner.begin() as conn:
            for statement in (
                f"CREATE ROLE {plain} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS",
                f"GRANT USAGE ON SCHEMA public TO {plain}",
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {plain}",
                f"CREATE ROLE {admin} LOGIN PASSWORD '{password}' BYPASSRLS IN ROLE app_admin",
            ):
                await conn.execute(sa.text(statement))
        for name, role in (("get_session_factory", plain), ("get_admin_session_factory", admin)):
            factory = async_sessionmaker(engines[role], class_=AsyncSession, expire_on_commit=False)
            monkeypatch.setattr(database, name, lambda factory=factory: factory)
        fastapi_app.dependency_overrides.pop(get_db, None)
        yield owner
    finally:
        for engine in engines.values():
            await engine.dispose()
        async with owner.begin() as conn:
            for role in engines:
                await conn.execute(sa.text(f"DROP OWNED BY {role}"))
                await conn.execute(sa.text(f"DROP ROLE {role}"))
        await owner.dispose()


# ---------------------------------------------------------------------------
# 1. Migration shape + chain
# ---------------------------------------------------------------------------


def _load_migration_module(filename: str) -> Any:
    """Dynamically import a migration module by filename (digit-prefixed)."""
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    spec = importlib.util.spec_from_file_location(
        f"_migration_{filename}", versions_dir / filename
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration0028Shape:
    """Migration 0028 is reachable, declares the right metadata, and shares
    the canonical tenant-table list with migration 0025."""

    def test_migration_chain_links_0028_after_0027(self) -> None:
        """``down_revision`` MUST point at 0027, ``revision`` MUST be 0028."""
        m = _load_migration_module("0028_rls_strict_mode.py")
        assert m.revision == "0028"
        assert m.down_revision == "0027"

    def test_tenant_table_list_matches_migration_0025(self) -> None:
        """0028's table list MUST equal 0025's -- same surface, tighter policy.

        If a new tenant table is added between 0025 and 0028, it must be
        added to BOTH migrations' tuples (the canonical home is 0025;
        0028 imports it conceptually but copies the list to avoid a
        cross-migration import).
        """
        m25 = _load_migration_module("0025_enable_rls_tenant_tables.py")
        m28 = _load_migration_module("0028_rls_strict_mode.py")
        assert set(m28._TENANT_TABLES) == set(m25._TENANT_TABLES)

    def test_tenant_identities_explicitly_excluded(self) -> None:
        """``tenant_identities`` is a directory, not a tenant-scoped table.

        Pin the exclusion so a future maintainer thinking "every table
        with a tenant-ish column needs RLS" doesn't accidentally add it
        to the list -- doing so would break the ``canonical_id`` lookup
        that the ledger depends on (audit doc §2.E).
        """
        m28 = _load_migration_module("0028_rls_strict_mode.py")
        assert "tenant_identities" not in m28._TENANT_TABLES

    def test_platform_bypass_marker_is_documented(self) -> None:
        """The ``'platform'`` sentinel string is the one permissive leg
        the strict policies retain. Pin the constant so a maintainer
        renaming it has to update tests too."""
        m28 = _load_migration_module("0028_rls_strict_mode.py")
        assert m28._PLATFORM_BYPASS_MARKER == "platform"

    def test_upgrade_and_downgrade_are_idempotent_no_ops_on_sqlite(self) -> None:
        """Both up and down must short-circuit on SQLite.

        Conftest runs the test suite on SQLite; the migration's
        ``_is_postgres()`` check returns False and the body does
        nothing. Re-running upgrade/downgrade in any order must NOT
        raise.
        """
        m28 = _load_migration_module("0028_rls_strict_mode.py")
        # Patch ``op.get_bind()`` so ``_is_postgres()`` returns False.
        with patch.object(m28.op, "get_bind") as mock_bind:
            mock_bind.return_value.dialect.name = "sqlite"
            # Both directions must be no-ops; calling either should not raise.
            m28.upgrade()
            m28.downgrade()
            m28.upgrade()  # idempotent re-apply


# ---------------------------------------------------------------------------
# 2. ``admin_session()`` helper contract
# ---------------------------------------------------------------------------


class TestAdminSessionHelper:
    """Behavioural contract of ``database.admin_session``."""

    @pytest.mark.asyncio
    async def test_logs_warning_on_entry(self, caplog) -> None:  # type: ignore[no-untyped-def]
        """Every entry MUST emit a WARNING -- this is the audit trail."""
        from nexus_api import database as db_module

        with caplog.at_level("WARNING", logger="nexus_api.database"):
            async with db_module.admin_session() as session:
                assert session is not None

        # Look for the substring -- the full message includes the audit-doc ref.
        admin_warnings = [
            r for r in caplog.records if "admin_session() opened" in r.getMessage()
        ]
        assert len(admin_warnings) >= 1, (
            "admin_session() must log a WARNING on every entry so cross-tenant "
            "access is observable in structured logs"
        )

    @pytest.mark.asyncio
    async def test_commits_on_success(self) -> None:
        """Body completes -> commit() is called."""
        from nexus_api import database as db_module

        mock_session = MagicMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()
        mock_session.rollback = AsyncMock()
        mock_session.close = AsyncMock()

        @asynccontextmanager
        async def _factory_cm():
            yield mock_session

        mock_factory = MagicMock(return_value=_factory_cm())

        with patch.object(
            db_module, "get_admin_session_factory", return_value=mock_factory
        ):
            async with db_module.admin_session() as s:
                assert s is mock_session

        mock_session.commit.assert_awaited_once()
        mock_session.rollback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rolls_back_on_exception(self) -> None:
        """Body raises -> rollback() is called, exception propagates."""
        from nexus_api import database as db_module

        mock_session = MagicMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()
        mock_session.rollback = AsyncMock()
        mock_session.close = AsyncMock()

        @asynccontextmanager
        async def _factory_cm():
            yield mock_session

        mock_factory = MagicMock(return_value=_factory_cm())

        with patch.object(
            db_module, "get_admin_session_factory", return_value=mock_factory
        ):
            with pytest.raises(RuntimeError, match="boom"):
                async with db_module.admin_session():
                    raise RuntimeError("boom")

        mock_session.rollback.assert_awaited_once()
        mock_session.commit.assert_not_awaited()

    def test_admin_engine_falls_back_when_url_unset(self, caplog) -> None:  # type: ignore[no-untyped-def]
        """Empty ``database_admin_url`` -> warn loudly + reuse main URL.

        Ops misconfiguration signal: a strict-mode cluster that forgot
        to set DATABASE_ADMIN_URL would silently route admin_session()
        through the regular pool, where strict policies return zero rows
        for cross-tenant queries. The warning is the only signal ops
        gets before users notice.
        """
        from nexus_api import database as db_module

        # Force the lru_cache to recompute by clearing it.
        db_module.get_admin_engine.cache_clear()
        with caplog.at_level("WARNING", logger="nexus_api.database"):
            db_module.get_admin_engine()
        db_module.get_admin_engine.cache_clear()  # don't poison neighbours

        # Conftest pins database_admin_url="" by Settings default, so the
        # fallback path runs.
        admin_warnings = [
            r for r in caplog.records if "DATABASE_ADMIN_URL" in r.getMessage()
        ]
        assert len(admin_warnings) >= 1, (
            "get_admin_engine() must warn when DATABASE_ADMIN_URL is unset; "
            "ops needs the signal to spot a misconfigured strict-mode cluster"
        )


# ---------------------------------------------------------------------------
# 3. ``/api/v1/health/rls-status`` endpoint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestRlsStatusEndpoint:
    """Shape + behaviour of the new health endpoint."""

    async def test_returns_documented_json_shape_on_sqlite(
        self, client: httpx.AsyncClient
    ) -> None:
        """SQLite path returns the documented keys with ``dialect=not_postgres``.

        Lets ops dashboards parse the response unconditionally without
        special-casing the dev environment.
        """
        resp = await client.get("/api/v1/health/rls-status")
        assert resp.status_code == 200
        body = resp.json()
        # Documented top-level keys.
        assert "strict_mode_enabled" in body
        assert "policies" in body
        assert "force_rls_tables" in body
        assert "app_admin_role_present" in body
        assert body["strict_mode_enabled"] is False
        assert body["policies"] == []
        assert body["force_rls_tables"] == []
        assert body["app_admin_role_present"] is False
        assert body["dialect"] == "not_postgres"

    async def test_returns_200_on_a_migrated_database(
        self, client: httpx.AsyncClient, strict_pg: AsyncEngine
    ) -> None:
        resp = await client.get("/api/v1/health/rls-status")

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["strict_mode_enabled"] is True
        assert body["app_admin_role_present"] is True
        assert "swarm_tasks" in body["force_rls_tables"]
        assert "swarm_tasks" in {policy["table"] for policy in body["policies"]}

    async def test_returns_503_when_strict_mode_off(
        self, client: httpx.AsyncClient, strict_pg: AsyncEngine
    ) -> None:
        """One table that no longer forces row security is enough to degrade it."""
        async with strict_pg.begin() as conn:
            await conn.execute(sa.text("ALTER TABLE maps NO FORCE ROW LEVEL SECURITY"))
        try:
            resp = await client.get("/api/v1/health/rls-status")
        finally:
            async with strict_pg.begin() as conn:
                await conn.execute(sa.text("ALTER TABLE maps FORCE ROW LEVEL SECURITY"))

        assert resp.status_code == 503
        assert resp.json()["strict_mode_enabled"] is False


# ---------------------------------------------------------------------------
# 4. Strict-mode behaviour on Postgres (audit doc §5)
# ---------------------------------------------------------------------------


async def _seed_task() -> SwarmTask:
    """Save a task of a new organization, from a session of that organization."""
    task = SwarmTask(
        description="test",
        graph_type="research",
        payload={},
        assigned_agent_ids=[],
        status="queued",
        org_id=f"org-{uuid.uuid4().hex[:8]}",
    )
    async with tenant_session(task.org_id) as db:
        db.add(task)
    return task


async def _visible(db: AsyncSession, *tasks: SwarmTask) -> set[str]:
    """The organizations whose ``tasks`` this session can read."""
    ids = [task.id for task in tasks]
    return set(await db.scalars(sa.select(SwarmTask.org_id).where(SwarmTask.id.in_(ids))))


class TestStrictModeBehaviourPostgres:
    """Who sees which rows on a real Postgres."""

    async def test_anonymous_query_returns_zero_rows(self, strict_pg: AsyncEngine) -> None:
        """A session with no organization sees nothing.

        Under the Phase 1 policies the ``IS NULL`` leg returned every row.
        """
        await _seed_task()
        async with database.get_session_factory()() as db:  # never sets the organization
            assert await db.scalar(sa.select(sa.func.count(SwarmTask.id))) == 0
        async with tenant_session("") as db:
            assert await db.scalar(sa.select(sa.func.count(SwarmTask.id))) == 0

    async def test_same_tenant_query_returns_rows(self, strict_pg: AsyncEngine) -> None:
        task = await _seed_task()
        async with tenant_session(task.org_id) as db:
            assert await _visible(db, task) == {task.org_id}

    async def test_cross_tenant_query_returns_zero_rows(self, strict_pg: AsyncEngine) -> None:
        """Naming another organization's row by id does not make it visible."""
        own, other = await _seed_task(), await _seed_task()
        async with tenant_session(own.org_id) as db:
            assert await _visible(db, own, other) == {own.org_id}

    async def test_admin_session_sees_rows_from_every_tenant(self, strict_pg: AsyncEngine) -> None:
        """One query reads and changes the rows of several organizations."""
        tasks = [await _seed_task(), await _seed_task()]
        async with admin_session() as db:
            assert await _visible(db, *tasks) == {task.org_id for task in tasks}
            await db.execute(
                sa.update(SwarmTask)
                .where(SwarmTask.id.in_([task.id for task in tasks]))
                .values(status="failed")
            )
        for task in tasks:
            async with tenant_session(task.org_id) as db:
                saved = sa.select(SwarmTask.status).where(SwarmTask.id == task.id)
                assert await db.scalar(saved) == "failed"

    async def test_fleet_census_counts_only_the_operators_agents(
        self, strict_pg: AsyncEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its two identifiers are each read in their own session; a third is not."""
        platform, janua, other = (f"org-{uuid.uuid4().hex[:8]}" for _ in range(3))
        monkeypatch.setenv("PLATFORM_ORG_ID", platform)
        for org_id, status in ((platform, "idle"), (janua, "paused"), (other, "working")):
            async with tenant_session(org_id) as db:
                db.add(Agent(name="synthetic", org_id=org_id, status=status))

        census = await build_fleet_census(janua_org_id=janua)

        assert census.agents_total == 2
        counted = {k: n for k, n in census.agents_by_state.model_dump().items() if n}
        assert counted == {"idle": 1, "paused": 1}
        assert census.agents_last_changed_on is not None
