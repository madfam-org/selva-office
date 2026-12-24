"""A task whose Redis publish failed reaches the workers later, exactly once.

The API saves a task and its queue message together, and the worker publishes
whatever message is still owed. The worker's connection names no organization,
so under migration 0028 it sees no ``swarm_tasks`` row unless it sets one; the
message table has no policy. SQLite has no row security, so these run the API
and the worker's own function on a real Postgres as a plain role that owns the
tables. They run when ``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway
database reachable as a role that can create roles (CI's test-nexus-api job sets it),
and create their own schema and login role and drop both.
"""

from __future__ import annotations

import importlib.util
import json
import os
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from nexus_api import database
from nexus_api.auth import get_current_user, require_a2a_caller
from nexus_api.database import Base, get_db, tenant_session
from nexus_api.main import app as fastapi_app
from nexus_api.models import SwarmTask
from nexus_api.routers import approvals, gateway
from selva_workers import __main__ as worker

_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")

_MIGRATION_0028 = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0028_rls_strict_mode.py"
)
_RLS_TABLES = ("swarm_tasks", "workflows", "compute_token_ledger", "task_events", "tenant_configs")
_USER = {"sub": "user-a", "roles": [], "org_id": "org-a", "email": "a@example.test"}


def _build(conn: sa.Connection) -> None:
    Base.metadata.create_all(conn)
    spec = importlib.util.spec_from_file_location("_migration_0028", _MIGRATION_0028)
    assert spec is not None and spec.loader is not None
    strict = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(strict)
    strict._TENANT_TABLES = _RLS_TABLES
    with Operations.context(MigrationContext.configure(conn)):
        for table in _RLS_TABLES:
            conn.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        strict._create_strict_policies()
        strict._force_rls_on_tenant_tables()


@dataclass
class Redis:
    """The task stream: refuses messages while ``down``, else keeps them."""

    down: bool = False
    stream: list[dict[str, Any]] = field(default_factory=list)

    async def execute_with_retry(self, command: str, *args: Any, **_: Any) -> str:
        if self.down:
            raise ConnectionError("redis is down")
        if command == "xadd":
            self.stream.append(json.loads(args[1]["data"]))
        return f"{len(self.stream)}-0"


@dataclass
class World:
    api: httpx.AsyncClient
    redis: Redis
    worker_url: str

    async def worker_pass(self) -> None:
        """One pass of the worker over the messages that are due."""
        async with tenant_session("platform") as db:
            await db.execute(sa.text("UPDATE swarm_task_outbox SET next_attempt_at = NULL"))
        await worker._publish_retryable_outbox(SimpleNamespace(database_url=self.worker_url), 10)

    async def task(self) -> dict[str, Any]:
        """The one task saved, read across organizations."""
        async with tenant_session("platform") as db:
            rows = await db.execute(
                sa.text("SELECT id::text, org_id, status, graph_type FROM swarm_tasks")
            )
            return dict(rows.mappings().one())


@pytest.fixture
async def world(
    client: httpx.AsyncClient, auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[World, None]:
    base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    schema = role = f"taskrls_{uuid.uuid4().hex[:12]}"
    password = uuid.uuid4().hex
    owner = create_async_engine(base, poolclass=NullPool)
    url = base.set(username=role, password=password)
    engine = create_async_engine(url, poolclass=NullPool)
    redis = Redis()
    for module in _PUBLISHERS:
        monkeypatch.setattr(f"{module}.get_redis_pool", lambda *_, **__: redis)
    monkeypatch.setattr(approvals.manager, "broadcast_to_org", AsyncMock())
    try:
        async with owner.begin() as conn:
            await conn.execute(
                sa.text(f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS")
            )
            await conn.execute(sa.text(f"GRANT {role} TO CURRENT_USER"))
            await conn.execute(sa.text(f"CREATE SCHEMA {schema} AUTHORIZATION {role}"))
            await conn.execute(sa.text(f"ALTER ROLE {role} SET search_path = {schema}"))
        async with engine.begin() as conn:
            await conn.run_sync(_build)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        monkeypatch.setattr(database, "get_session_factory", lambda: factory)
        fastapi_app.dependency_overrides.pop(get_db, None)
        fastapi_app.dependency_overrides[get_current_user] = _signed_in
        fastapi_app.dependency_overrides[require_a2a_caller] = lambda: _USER
        client.headers.update(auth_headers)
        yield World(client, redis, url.render_as_string(hide_password=False))
    finally:
        fastapi_app.dependency_overrides.pop(get_current_user, None)
        fastapi_app.dependency_overrides.pop(require_a2a_caller, None)
        await engine.dispose()
        async with owner.begin() as conn:
            await conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await conn.execute(sa.text(f"DROP ROLE IF EXISTS {role}"))
        await owner.dispose()


# Every module that publishes to the task stream in these cases.
_PUBLISHERS = (
    "nexus_api.services.task_outbox",
    "nexus_api.routers.swarms",
    "selva_workers.__main__",
)


async def _signed_in() -> dict[str, Any]:
    from nexus_api.middleware.security import org_id_var

    org_id_var.set(_USER["org_id"])  # as the real get_current_user does
    return _USER


async def _post(world: World, path: str, body: dict[str, Any]) -> None:
    resp = await world.api.post(path, json=body)
    assert resp.status_code in (200, 201), resp.text


async def _dispatch(world: World) -> None:
    await _post(
        world, "/api/v1/swarms/dispatch", {"description": "Look it up", "graph_type": "research"}
    )


async def _invoice(world: World) -> None:
    body = {"receptor_rfc": "XAXX010101000", "conceptos": [{"descripcion": "x", "importe": 1}]}
    await _post(world, "/api/v1/invoices/generate", body)


async def _a2a(world: World) -> None:
    await _post(
        world, "/api/v1/a2a/tasks/send", {"description": "Look it up", "graph_type": "research"}
    )


async def _wave(world: World) -> None:
    event = {"type": "ci_failure", "payload": {"title": "Build broke"}}
    await approvals._handle_wave({"source": "github", "events": [event]}, org_id="org-a")


_CREATORS = [
    pytest.param(_dispatch, "org-a", "research", id="dispatch"),
    pytest.param(_invoice, "org-a", "billing", id="invoice"),
    pytest.param(_a2a, "a2a-external", "research", id="a2a"),
    pytest.param(_wave, "org-a", "coding", id="wave"),
]
_Creator = Callable[[World], Awaitable[None]]


@pytest.mark.parametrize(("create", "org_id", "graph_type"), _CREATORS)
async def test_a_task_saved_while_redis_is_down_runs_once_when_it_is_back(
    world: World, create: _Creator, org_id: str, graph_type: str
) -> None:
    world.redis.down = True
    await create(world)
    await world.worker_pass()
    task = await world.task()
    assert (task["org_id"], task["status"], world.redis.stream) == (org_id, "pending", [])

    world.redis.down = False
    await world.worker_pass()
    await world.worker_pass()

    [message] = world.redis.stream
    assert (message["task_id"], message["org_id"]) == (task["id"], org_id)
    assert message["graph_type"] == graph_type
    assert (await world.task())["status"] == "queued"


@pytest.mark.parametrize(("create", "org_id", "graph_type"), _CREATORS)
async def test_a_published_task_is_not_published_again(
    world: World, create: _Creator, org_id: str, graph_type: str
) -> None:
    await create(world)
    await world.worker_pass()

    [message] = world.redis.stream
    task = await world.task()
    assert (message["task_id"], message["org_id"]) == (task["id"], org_id)
    assert (task["graph_type"], task["status"]) == (graph_type, "queued")


async def test_a_task_that_already_started_keeps_its_status(world: World) -> None:
    world.redis.down = True
    await _invoice(world)
    async with tenant_session("org-a") as db:
        await db.execute(sa.text("UPDATE swarm_tasks SET status = 'running'"))

    world.redis.down = False
    await world.worker_pass()
    assert (await world.task())["status"] == "running"


async def test_tasks_with_no_message_owed_never_run(world: World) -> None:
    """A task-board card, and a task left ``pending`` before messages were kept."""
    operator = SimpleNamespace(org_id="org-a", user_sub="user-a", channel="slack")
    await gateway._handle_gateway_task_command(operator, "/task create Call the printer")
    async with tenant_session("org-b") as db:
        db.add(SwarmTask(description="old", graph_type="coding", status="pending", org_id="org-b"))

    await world.worker_pass()

    assert world.redis.stream == []
    async with tenant_session("platform") as db:
        statuses = await db.scalars(sa.text("SELECT status FROM swarm_tasks"))
        assert list(statuses) == ["pending", "pending"]
