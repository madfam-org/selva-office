"""Approval and decision writes, and the dashboards over them, under FORCEd RLS.

Each of these requests writes rows of more than one organization, or of an
organization the caller's token does not name, while a session may only write
rows of the organization it was opened for. A schedule change writes only the
caller's own organization, and must do it before the commit that ends the
session's setting. The two decision dashboards read every organization's rows,
for platform administrators only. SQLite has no row security, so
these drive the routes on a real Postgres as a plain role that owns the
tables. They run when ``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway
database reachable as a role that can create roles (CI's test-nexus-api job sets it),
and create their own schema and login role and drop both.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx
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

from nexus_api import config as _cfg_mod
from nexus_api import database
from nexus_api.auth import get_current_user
from nexus_api.database import Base, get_db, tenant_session
from nexus_api.main import app as fastapi_app
from nexus_api.middleware.security import org_id_var
from nexus_api.models import (
    ApprovalStatus,
    CommandApprovalRequest,
    HitlConfidence,
    HitlDecision,
    HitlOutcome,
)

_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")
_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
_RLS_TABLES = ("task_events", "hitl_decisions", "hitl_confidence")
_WORKER_TOKEN = "test-worker-token"
# The command approval routes file their decisions under ``*``.
_DECISION_ORGS = ["*", "org-a", "org-b"]

pytestmark = pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")


def _migration(filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build(conn: sa.Connection) -> None:
    parents = ("workflows", "swarm_tasks", "departments", "agents", "task_events")
    Base.metadata.create_all(conn, tables=[Base.metadata.tables[t] for t in parents])
    strict = _migration("0028_rls_strict_mode.py")
    strict._TENANT_TABLES = _RLS_TABLES
    with Operations.context(MigrationContext.configure(conn)):
        _migration("0023_add_hitl_confidence_tables.py").upgrade()
        _migration("0031_add_scheduled_actions.py").upgrade()
        _migration("0045_add_schedules.py").upgrade()
        _migration("0046_add_command_approval_requests.py").upgrade()
        _migration("0047_add_schedule_approval.py").upgrade()
        for table in _RLS_TABLES:
            conn.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        strict._create_strict_policies()
        strict._force_rls_on_tenant_tables()


@pytest.fixture
async def pg(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncEngine, None]:
    """The app on Postgres: the real ``get_db`` and ``tenant_session``, a plain role."""
    base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    schema = role = f"approvalrls_{uuid.uuid4().hex[:12]}"
    password = uuid.uuid4().hex
    owner = create_async_engine(base, poolclass=NullPool)
    engine = create_async_engine(
        base.set(username=role, password=password),
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with owner.begin() as conn:
            await conn.execute(
                sa.text(f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS")
            )
            await conn.execute(sa.text(f"GRANT {role} TO CURRENT_USER"))
            await conn.execute(sa.text(f"CREATE SCHEMA {schema} AUTHORIZATION {role}"))
        async with engine.begin() as conn:
            await conn.run_sync(_build)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        monkeypatch.setattr(database, "get_session_factory", lambda: factory)
        fastapi_app.dependency_overrides.pop(get_db, None)
        yield engine
    finally:
        fastapi_app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()
        async with owner.begin() as conn:
            await conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(sa.text(f"DROP ROLE IF EXISTS {role}"))
        await owner.dispose()


def _sign_in(user: dict[str, Any]) -> None:
    async def _user() -> dict[str, Any]:
        org_id_var.set(user["org_id"])  # as the real get_current_user does
        return user

    fastapi_app.dependency_overrides[get_current_user] = _user


def _sign_in_administrator(org_id: str) -> None:
    """A platform administrator whose token names ``org_id``."""
    _sign_in({"sub": "admin-1", "roles": [], "org_id": org_id, "is_admin": True})


async def _pending_request() -> str:
    request_id = str(uuid.uuid4())
    async with tenant_session("platform") as db:
        db.add(CommandApprovalRequest(id=request_id, run_id="run-1", command="x", reason="y"))
    return request_id


async def _rows(sql: str, org_id: str = "platform") -> list[tuple[Any, ...]]:
    async with tenant_session(org_id) as db:
        return [tuple(row) for row in await db.execute(sa.text(sql))]


@pytest.mark.parametrize("org_id", ["org-a", "platform"])
@pytest.mark.parametrize(
    ("action", "status", "outcome"),
    [
        ("approve", ApprovalStatus.APPROVED, "approved_clean"),
        ("deny", ApprovalStatus.DENIED, "rejected"),
    ],
)
async def test_a_resolution_is_saved_with_its_decision_and_event(
    client: httpx.AsyncClient,
    pg: AsyncEngine,
    org_id: str,
    action: str,
    status: ApprovalStatus,
    outcome: str,
) -> None:
    request_id = await _pending_request()
    _sign_in_administrator(org_id)

    resp = await client.post(
        f"/api/v1/command-approvals/{request_id}/{action}", headers={"Authorization": "x"}
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == status.value
    assert await _rows("SELECT id, status, resolved_by FROM command_approval_requests") == [
        (request_id, status.value, "admin-1")
    ]
    assert await _rows("SELECT org_id, outcome::text, approver_id FROM hitl_decisions") == [
        ("*", outcome, "admin-1")
    ]
    assert await _rows("SELECT org_id, n_observed FROM hitl_confidence") == [("*", 1)]
    assert await _rows("SELECT org_id, event_type FROM task_events") == [
        ("platform", f"command_approval.{status.value}")
    ]


async def test_a_resolution_survives_a_failed_decision_and_event(
    client: httpx.AsyncClient, pg: AsyncEngine
) -> None:
    request_id = await _pending_request()
    async with pg.begin() as conn:
        await conn.execute(sa.text("DROP TABLE hitl_decisions, task_events"))
    _sign_in_administrator("org-a")

    resp = await client.post(
        f"/api/v1/command-approvals/{request_id}/approve", headers={"Authorization": "x"}
    )

    assert resp.status_code == 200, resp.text
    assert await _rows("SELECT status FROM command_approval_requests") == [("approved",)]


@pytest.mark.parametrize("org_id", ["org-a", "default", "platform"])
async def test_a_posted_decision_is_saved_for_the_organization_it_names(
    client: httpx.AsyncClient, pg: AsyncEngine, monkeypatch: pytest.MonkeyPatch, org_id: str
) -> None:
    monkeypatch.setattr(_cfg_mod.get_settings(), "worker_api_token", _WORKER_TOKEN)

    for n_observed in (1, 2):  # the second finds the bucket the first one wrote
        resp = await client.post(
            "/api/v1/hitl/decisions",
            json={
                "agent_id": "agent-1",
                "action_category": "email_send",
                "org_id": org_id,
                "outcome": "approved_clean",
            },
            headers={"Authorization": f"Bearer {_WORKER_TOKEN}"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["n_observed"] == n_observed

    assert (
        await _rows("SELECT org_id, outcome::text FROM hitl_decisions", org_id)
        == [(org_id, "approved_clean")] * 2
    )
    assert await _rows("SELECT org_id, n_observed FROM hitl_confidence", org_id) == [(org_id, 2)]
    assert (
        await _rows("SELECT org_id, event_type FROM task_events", org_id)
        == [(org_id, "hitl_confidence.config_updated")] * 2
    )
    for table in _RLS_TABLES:
        assert await _rows(f"SELECT 1 FROM {table}", "org-b") == []


async def test_a_schedule_change_is_saved_with_its_event(
    client: httpx.AsyncClient, pg: AsyncEngine
) -> None:
    client.headers["Authorization"] = "x"
    schedules = "/api/v1/schedules/"
    _sign_in_administrator("org-a")
    post = {"platform": "bluesky", "text": "hello"}
    body = {"cron_expr": "0 9 * * MON", "action": "social_post", "payload": post}

    created = await client.post(schedules, json=body)
    assert created.status_code == 201, created.text
    schedule = schedules + created.json()["id"]
    for decision in ("approved", "denied"):
        resp = await client.patch(f"{schedule}/hitl", json={"decision": decision})
        assert resp.status_code == 200, resp.text
        assert await _rows("SELECT org_id, hitl_status FROM schedules") == [("org-a", decision)]

    _sign_in_administrator("org-b")  # a platform administrator may cancel any schedule
    resp = await client.delete(schedule)
    assert resp.status_code == 204, resp.text

    assert await _rows("SELECT id FROM schedules") == []
    assert await _rows("SELECT org_id, event_type FROM task_events ORDER BY created_at") == [
        ("org-a", "schedule.created"),
        ("org-a", "schedule.approved"),
        ("org-a", "schedule.denied"),
        ("org-b", "schedule.deleted"),
    ]


async def _one_decision_per_organization() -> None:
    for org_id in _DECISION_ORGS:
        row = {
            "bucket_key": f"bucket-{org_id}",
            "action_category": "email_send",
            "org_id": org_id,
            "context_signature": "sig",
        }
        async with tenant_session(org_id) as db:
            db.add(HitlDecision(outcome=HitlOutcome.APPROVED_CLEAN, **row))
            db.add(HitlConfidence(n_observed=1, **row))


# org-a has rows of its own, org-c has none.
@pytest.mark.parametrize("org_id", ["org-a", "org-c", "platform"])
async def test_the_dashboards_show_an_administrator_every_organization(
    client: httpx.AsyncClient, pg: AsyncEngine, org_id: str
) -> None:
    await _one_decision_per_organization()
    _sign_in_administrator(org_id)

    resp = await client.get("/api/v1/hitl/decisions", headers={"Authorization": "x"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 3
    assert sorted(d["org_id"] for d in resp.json()["decisions"]) == _DECISION_ORGS

    resp = await client.get("/api/v1/hitl/confidence", headers={"Authorization": "x"})
    assert resp.status_code == 200, resp.text
    assert (resp.json()["total_buckets"], resp.json()["total_decisions"]) == (3, 3)
    assert sorted(b["org_id"] for b in resp.json()["buckets"]) == _DECISION_ORGS


@pytest.mark.parametrize("wanted", ["*", "org-b"])
async def test_the_organization_filter_returns_only_that_organization(
    client: httpx.AsyncClient, pg: AsyncEngine, wanted: str
) -> None:
    await _one_decision_per_organization()
    _sign_in_administrator("org-a")

    resp = await client.get(
        "/api/v1/hitl/confidence", params={"org_id": wanted}, headers={"Authorization": "x"}
    )

    assert resp.status_code == 200, resp.text
    assert [b["org_id"] for b in resp.json()["buckets"]] == [wanted]


@pytest.mark.parametrize("path", ["/api/v1/hitl/confidence", "/api/v1/hitl/decisions"])
@pytest.mark.parametrize(
    "user",
    [
        {"sub": "u", "roles": ["admin"], "org_roles": ["admin"], "org_id": "org-a"},
        {"sub": "service:worker", "roles": ["service", "worker"], "org_id": "platform"},
    ],
    ids=["organization-admin", "worker-token"],
)
async def test_the_dashboards_refuse_anyone_else_before_a_row_is_read(
    client: httpx.AsyncClient, pg: AsyncEngine, user: dict[str, Any], path: str
) -> None:
    await _one_decision_per_organization()
    _sign_in({**user, "is_admin": False})
    statements: list[str] = []

    @sa.event.listens_for(pg.sync_engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    resp = await client.get(path, headers={"Authorization": "x"})

    assert resp.status_code == 403, resp.text
    assert statements == []
