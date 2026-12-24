"""Changes and their activity events under the strict, FORCEd RLS of migration 0028.

``app.current_org_id`` lasts for one transaction, so an event written after the
change was committed is refused, and the request then fails although the change
was saved. SQLite has no row security, so these drive the routes on a real
Postgres as a plain role that owns the tables. They run when
``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway database reachable as a role
that can create roles (CI's test-nexus-api job sets it), and create their own schema
and login role and drop both.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, PendingRollbackError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

import selva_redis_pool
from nexus_api import config as _cfg_mod
from nexus_api import database
from nexus_api.auth import get_current_user
from nexus_api.database import Base, get_db, tenant_session
from nexus_api.main import app as fastapi_app
from nexus_api.middleware.security import org_id_var
from nexus_api.models import AgentHoursLedger, Artifact, SwarmTask, TenantConfig
from nexus_api.routers import artifacts

_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")
_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
_RLS_TABLES = ("swarm_tasks", "artifacts", "tenant_configs", "task_events")
_SECRET = "test-secret"

pytestmark = pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")


def _migration(filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build(conn: sa.Connection) -> None:
    others = (
        "workflows",
        "departments",
        "agents",
        "tenant_identities",
        "task_history",
        "agent_hours_ledger",
    )
    Base.metadata.create_all(conn, tables=[Base.metadata.tables[t] for t in others + _RLS_TABLES])
    strict = _migration("0028_rls_strict_mode.py")
    strict._TENANT_TABLES = _RLS_TABLES
    with Operations.context(MigrationContext.configure(conn)):
        for table in _RLS_TABLES:
            conn.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        strict._create_strict_policies()
        strict._force_rls_on_tenant_tables()
        _migration("0048_agent_hours_ledger_rls.py").upgrade()


@pytest.fixture
async def pg(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncEngine, None]:
    """The app on Postgres: the real ``get_db`` and ``tenant_session``, a plain role."""
    base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    schema = role = f"eventrls_{uuid.uuid4().hex[:12]}"
    password = uuid.uuid4().hex
    owner = create_async_engine(base, poolclass=NullPool)
    engine = create_async_engine(
        base.set(username=role, password=password),
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    redis = MagicMock(execute_with_retry=AsyncMock(return_value=True))
    monkeypatch.setattr(selva_redis_pool, "get_redis_pool", lambda **_: redis)
    settings = _cfg_mod.get_settings()
    monkeypatch.setattr(settings, "billing_via_dhanam", False)
    for name in ("stripe_webhook_secret", "dhanam_webhook_secret", "worker_api_token"):
        monkeypatch.setattr(settings, name, _SECRET)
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


async def _rows(sql: str, org_id: str = "org-a") -> list[tuple[Any, ...]]:
    async with tenant_session(org_id) as db:
        return [tuple(row) for row in await db.execute(sa.text(sql))]


async def _seed_subscription(status: str) -> None:
    async with tenant_session("org-a") as db:
        db.add(TenantConfig(org_id="org-a", stripe_customer_id="cus_1", subscription_status=status))


async def _stripe(client: httpx.AsyncClient, event_type: str) -> httpx.Response:
    invoice = {"id": "in_1", "customer": "cus_1", "amount_paid": 100, "amount_due": 100}
    body = json.dumps(
        {"id": "evt_1", "object": "event", "type": event_type, "data": {"object": invoice}}
    )
    now = int(time.time())
    signature = hmac.new(_SECRET.encode(), f"{now}.{body}".encode(), hashlib.sha256).hexdigest()
    return await client.post(
        "/api/v1/stripe/webhook",
        content=body,
        headers={"stripe-signature": f"t={now},v1={signature}"},
    )


async def _dhanam(client: httpx.AsyncClient, event_type: str) -> httpx.Response:
    data = {"organization_id": "org-a", "invoice_id": "in_1", "amount_cents": 100}
    body = json.dumps({"id": "evt_1", "type": event_type, "data": data}).encode()
    signature = hmac.new(_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return await client.post(
        "/api/v1/billing/webhooks/dhanam", content=body, headers={"x-dhanam-signature": signature}
    )


async def test_deleting_an_artifact_saves_its_event(
    client: httpx.AsyncClient, pg: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _user() -> dict[str, Any]:
        org_id_var.set("org-a")  # as the real get_current_user does
        return {"sub": "user-1", "roles": [], "org_id": "org-a"}

    fastapi_app.dependency_overrides[get_current_user] = _user
    monkeypatch.setattr(artifacts, "_storage", AsyncMock())
    artifact = Artifact(name="a.txt", storage_path="a", content_hash="h", org_id="org-a")
    async with tenant_session("org-a") as db:
        db.add(artifact)

    resp = await client.delete(f"/api/v1/artifacts/{artifact.id}", headers={"Authorization": "x"})

    assert resp.status_code == 200, resp.text
    assert await _rows("SELECT id FROM artifacts") == []
    assert await _rows("SELECT org_id, event_type FROM task_events") == [
        ("org-a", "artifact.deleted")
    ]
    assert await _rows("SELECT 1 FROM task_events", "org-b") == []


async def test_creating_a_tenant_identity_saves_its_event(
    client: httpx.AsyncClient, pg: AsyncEngine
) -> None:
    resp = await client.post(
        "/api/v1/tenant-identities",
        json={"canonical_id": "org-a", "legal_name": "Org A"},
        headers={"Authorization": f"Bearer {_SECRET}"},
    )

    assert resp.status_code == 201, resp.text
    assert await _rows("SELECT canonical_id FROM tenant_identities") == [("org-a",)]
    assert await _rows("SELECT org_id, event_type FROM task_events") == [
        ("org-a", "tenant.identity_updated")
    ]


@pytest.mark.parametrize("deliver", [_stripe, _dhanam])
@pytest.mark.parametrize(
    ("before", "event_type", "after", "saved_event"),
    [
        ("active", "invoice.payment_failed", "past_due", "billing.payment_failed"),
        ("past_due", "invoice.paid", "active", "billing.invoice_paid"),
        ("active", "invoice.paid", "active", "billing.invoice_paid"),
    ],
)
async def test_an_invoice_webhook_saves_the_status_and_its_event(
    client: httpx.AsyncClient,
    pg: AsyncEngine,
    deliver: Callable[[httpx.AsyncClient, str], Awaitable[httpx.Response]],
    before: str,
    event_type: str,
    after: str,
    saved_event: str,
) -> None:
    await _seed_subscription(before)

    resp = await deliver(client, event_type)

    assert resp.status_code == 200, resp.text
    assert await _rows("SELECT subscription_status FROM tenant_configs") == [(after,)]
    assert await _rows("SELECT org_id, event_type FROM task_events") == [("org-a", saved_event)]


@pytest.mark.parametrize("deliver", [_stripe, _dhanam])
async def test_an_invoice_webhook_that_fails_saves_nothing(
    client: httpx.AsyncClient,
    pg: AsyncEngine,
    deliver: Callable[[httpx.AsyncClient, str], Awaitable[httpx.Response]],
) -> None:
    """The sender retries a failed delivery, so it must not leave half of it behind."""
    await _seed_subscription("active")
    async with pg.begin() as conn:
        await conn.execute(sa.text("DROP TABLE task_events"))

    with pytest.raises(PendingRollbackError):  # the server answers 500
        await deliver(client, "invoice.payment_failed")

    assert await _rows("SELECT subscription_status FROM tenant_configs") == [("active",)]


@pytest.mark.parametrize("named_org", ["org-a", None])
async def test_completing_a_task_records_its_hours_for_its_own_organization(
    client: httpx.AsyncClient,
    pg: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    named_org: str | None,
) -> None:
    """A worker names the task's organization, or none and gets ``platform``."""
    monkeypatch.setattr(_cfg_mod.get_settings(), "dev_auth_bypass", False)
    headers = {"Authorization": f"Bearer {_SECRET}"}
    task = SwarmTask(
        description="metered work",
        graph_type="research",
        assigned_agent_ids=["agent-1"],
        payload={},
        status="running",
        org_id="org-a",
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )
    async with tenant_session("org-a") as db:
        db.add(task)

    resp = await client.patch(
        f"/api/v1/swarms/tasks/{task.id}",
        json={"status": "completed"},
        headers=headers | ({"X-Selva-Tenant-Org": named_org} if named_org else {}),
    )

    assert resp.status_code == 200, resp.text
    hours = "SELECT org_id, round(agent_hours, 2)::text FROM agent_hours_ledger"
    assert await _rows(hours) == [("org-a", "1.00")]
    assert await _rows(hours, "org-b") == []
    for org_id, tasks in (("org-a", 1), ("org-b", 0)):
        usage = await client.get(
            "/api/v1/billing/agent-hours", headers=headers | {"X-Selva-Tenant-Org": org_id}
        )
        assert usage.json()["task_count"] == tasks, usage.text


async def test_hours_cannot_be_recorded_for_another_organization(pg: AsyncEngine) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session("org-b") as db:
            db.add(AgentHoursLedger(org_id="org-a"))
