"""Migration 0046 and the enum columns behind the human-approval records.

No migration created ``command_approval_requests``, and ``hitl_decisions`` and
``hitl_confidence`` refused every insert: the models stored the enum member's
name while migration 0023 created the Postgres enums with the values. SQLite
accepts either, so ``TestOnPostgres`` runs the migrations and writes through
the application's own functions on a real Postgres. It runs when
``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway database reachable as a role
that can create roles (CI's test-nexus-api job sets it), and it creates its own schema
and login role and drops both.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from nexus_api import database
from nexus_api.models import (
    ApprovalStatus,
    CommandApprovalRequest,
    HitlConfidence,
    HitlConfidenceTier,
    HitlDecision,
    HitlOutcome,
)
from nexus_api.routers.command_approvals import list_pending
from nexus_api.routers.hitl_confidence import _load_bucket_state, _persist_decision_and_bucket
from selva_permissions import INITIAL_BUCKET_STATE, DecisionOutcome, apply_decision
from selva_tools.approval import _persist_and_broadcast

_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
_FILE = "0046_add_command_approval_requests.py"
_TABLE = "command_approval_requests"


def _load(filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(conn: sa.Connection, filename: str, step: str = "upgrade") -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(_load(filename), step)()


def test_chain_links_0046_after_0045() -> None:
    m = _load(_FILE)
    assert m.revision == "0046"
    assert m.down_revision == "0045"


def test_creates_the_model_columns_and_reruns_safely() -> None:
    engine = sa.create_engine("sqlite://")
    for _ in range(2):
        with engine.begin() as conn:
            _run(conn, _FILE)

    model = CommandApprovalRequest.__table__
    inspector = sa.inspect(engine)
    created = {c["name"]: c["nullable"] for c in inspector.get_columns(_TABLE)}
    assert created == {c.name: c.nullable for c in model.columns}
    assert {ix["name"] for ix in inspector.get_indexes(_TABLE)} == {ix.name for ix in model.indexes}

    with engine.begin() as conn:
        _run(conn, _FILE, "downgrade")
    assert _TABLE not in sa.inspect(engine).get_table_names()


_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")


@pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")
class TestOnPostgres:
    @pytest.fixture
    async def app(self) -> AsyncGenerator[AsyncEngine, None]:
        """An engine for a plain role that ran the migrations, as in production."""
        base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
        schema = role = f"approvals_{uuid.uuid4().hex[:12]}"
        password = uuid.uuid4().hex
        owner = create_async_engine(base, poolclass=NullPool)
        app = create_async_engine(
            base.set(username=role, password=password),
            poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema}},
        )
        try:
            async with owner.begin() as conn:
                await conn.execute(
                    sa.text(
                        f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS"
                    )
                )
                await conn.execute(sa.text(f"GRANT {role} TO CURRENT_USER"))
                await conn.execute(sa.text(f"CREATE SCHEMA {schema} AUTHORIZATION {role}"))
            async with app.begin() as conn:
                await conn.run_sync(_run, "0023_add_hitl_confidence_tables.py")
                await conn.run_sync(_run, _FILE)
                await conn.run_sync(_run, _FILE)  # a re-run is a no-op
            yield app
        finally:
            await app.dispose()
            async with owner.begin() as conn:
                await conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
                await conn.execute(sa.text(f"DROP ROLE IF EXISTS {role}"))
            await owner.dispose()

    async def test_a_command_approval_request_is_stored_and_listed(
        self, app: AsyncEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The writer logs and swallows database errors, so assert on the row.
        factory = async_sessionmaker(app, class_=AsyncSession, expire_on_commit=False)
        monkeypatch.setattr(database, "async_session_factory", factory)
        ids = {status: str(uuid.uuid4()) for status in ApprovalStatus}
        for request_id in ids.values():
            await _persist_and_broadcast(request_id, "run-1", "make clean", "needs a person")

        async with factory() as db:
            assert {r.id for r in await list_pending(user={}, db=db)} == set(ids.values())
            for status, request_id in ids.items():
                row = await db.get(CommandApprovalRequest, request_id)
                assert row is not None
                row.status = status
            await db.commit()

        async with factory() as db:
            stored = await db.execute(sa.text(f"SELECT id, status FROM {_TABLE}"))
            assert dict(stored.tuples().all()) == {i: s.value for s, i in ids.items()}
            pending = await list_pending(user={}, db=db)
            assert [(r.id, r.status) for r in pending] == [
                (ids[ApprovalStatus.PENDING], ApprovalStatus.PENDING)
            ]

    async def test_every_decision_outcome_is_stored_as_its_value(self, app: AsyncEngine) -> None:
        state = INITIAL_BUCKET_STATE
        async with AsyncSession(app) as db:
            for outcome in DecisionOutcome:
                state = apply_decision(state, outcome)
                await _persist_decision_and_bucket(
                    db,
                    agent_id="agent-1",
                    action_category="llm_call",
                    org_id="org-a",
                    context_signature="sig",
                    bucket_key="bucket-1",
                    next_state=state,
                    outcome=outcome,
                    approver_id=None,
                    latency_ms=None,
                    payload_hash=None,
                    diff_hash=None,
                    parent_decision_id=None,
                    notes=None,
                )
            await db.commit()

        async with AsyncSession(app) as db:
            stored = await db.execute(sa.text("SELECT outcome::text FROM hitl_decisions"))
            assert set(stored.scalars()) == {o.value for o in HitlOutcome}
            assert set(await db.scalars(sa.select(HitlDecision.outcome))) == set(HitlOutcome)
            row, loaded = await _load_bucket_state(db, "bucket-1")
            assert row is not None
            assert (loaded.n_observed, loaded.tier) == (state.n_observed, state.tier)

    async def test_every_confidence_tier_is_stored_as_its_value(self, app: AsyncEngine) -> None:
        async with AsyncSession(app) as db:
            db.add_all(
                HitlConfidence(
                    bucket_key=tier.name,
                    action_category="llm_call",
                    org_id="org-a",
                    context_signature="sig",
                    tier=tier,
                )
                for tier in HitlConfidenceTier
            )
            await db.commit()

        async with AsyncSession(app) as db:
            stored = await db.execute(sa.text("SELECT bucket_key, tier::text FROM hitl_confidence"))
            assert dict(stored.tuples().all()) == {t.name: t.value for t in HitlConfidenceTier}
            assert set(await db.scalars(sa.select(HitlConfidence.tier))) == set(HitlConfidenceTier)
