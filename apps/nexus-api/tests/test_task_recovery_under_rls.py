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

import asyncio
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
from nexus_api.models import SwarmTask, SwarmTaskOutbox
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


async def _due(
    org: str, kind: str, *, status: str = "pending", envelope: dict[str, Any] | None = None
) -> str:
    """Represent old deliveries without creating, charging or dispatching new work."""
    async with tenant_session(org) as db:
        task = SwarmTask(description="Example", graph_type=kind, status=status, org_id=org)
        db.add(task)
        await db.flush()
        data = {"org_id": org, "task_id": str(task.id), "graph_type": kind, **(envelope or {})}
        db.add(
            SwarmTaskOutbox(
                task_id=task.id,
                org_id=org,
                payload=data,
                status="retryable",
                retry_count=2,
                last_error="previous refusal",
            )
        )
        await db.flush()
        return str(task.id)


async def _stored() -> dict[str, tuple[str, str]]:
    async with tenant_session("platform") as db:
        rows = await db.execute(
            sa.text(
                "SELECT t.id::text, row_to_json(t)::text, row_to_json(o)::text "
                "FROM swarm_tasks AS t JOIN swarm_task_outbox AS o ON o.task_id = t.id"
            )
        )
        return {key: (task, outbox) for key, task, outbox in rows}


async def test_held_history_cannot_starve_later_tasks_or_change_tenants(world: World) -> None:
    """A whole page of current-looking but invalid envelopes must not consume the limit."""
    held = [
        await _due("org-a", "sequential"),
        await _due("org-a", "parallel"),
        await _due("org-a", "coding", envelope={"graph_type": None}),
        await _due("org-a", "custom"),
        await _due("org-a", "research", envelope={"org_id": "org-b"}),
        await _due("org-b", "research", envelope={"graph_type": "coding"}),
        await _due("org-b", "coding", envelope={"payload": []}),
        await _due("org-b", "coding", status="backlog"),
        await _due("org-b", "coding", status="running"),
        await _due("org-b", "coding", status="completed"),
    ]
    first = await _due("org-b", "research")
    second = await _due("org-a", "coding")
    before = await _stored()
    options = SimpleNamespace(database_url=world.worker_url)
    assert await worker._publish_retryable_outbox(options, 1) == 1
    assert await worker._publish_retryable_outbox(options, 1) == 1
    assert await worker._publish_retryable_outbox(options, 1) == 0
    assert [(item["task_id"], item["org_id"]) for item in world.redis.stream] == [
        (first, "org-b"),
        (second, "org-a"),
    ]
    after = await _stored()
    assert before.keys() == after.keys()
    for key in held:
        assert after[key] == before[key]
    for key in (first, second):
        assert json.loads(after[key][0])["status"] == "queued"
        assert json.loads(after[key][1])["status"] == "sent"


async def test_reaper_skips_in_progress_claims_and_mismatched_bridge_records(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import asynccontextmanager

    from nexus_api.routers.swarms import reap_stale_tasks

    @asynccontextmanager
    async def sweep_session() -> AsyncGenerator[AsyncSession, None]:
        # Match the operator's visibility through the test schema's strict policies.
        async with tenant_session("platform") as db:
            await db.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
            yield db

    monkeypatch.setattr(database, "admin_session", sweep_session)
    locked = await _due("org-a", "research")
    ordinary = await _due("org-b", "coding", envelope={"source": "api"})
    bridge = await _due("a2a-external", "research", envelope={"source": "a2a"})
    held = [
        await _due("org-b", "research", envelope={"source": "a2a"}),
        await _due("a2a-external", "research", envelope={"source": "api"}),
        await _due("a2a-external", "project", envelope={"source": "a2a"}),
        await _due("org-b", "sequential"),
    ]
    async with tenant_session("platform") as db:
        await db.execute(sa.text("UPDATE swarm_tasks SET created_at = now() - interval '2 hours'"))
    before = await _stored()
    operator = {"roles": ["service"]}
    async with tenant_session("org-a") as claim:
        # A worker has started, but has not yet committed, when the sweep runs.
        await claim.execute(sa.text("UPDATE swarm_tasks SET status = 'running'"))
        assert await reap_stale_tasks(user=operator) == {"reaped": 2}

    assert await reap_stale_tasks(user=operator) == {"reaped": 0}
    after = await _stored()
    assert before.keys() == after.keys()
    assert json.loads(after[locked][0])["status"] == "running"
    for key in (ordinary, bridge):
        assert json.loads(after[key][0])["status"] == "failed"
    for key in held:
        assert after[key] == before[key]
    assert all(after[key][1] == before[key][1] for key in before)


async def test_busy_task_is_skipped_then_published_once_on_the_next_pass(world: World) -> None:
    locked = await _due("org-a", "coding")
    free = await _due("org-b", "research")
    options = SimpleNamespace(database_url=world.worker_url)
    async with tenant_session("org-a") as db:
        row = await db.execute(sa.text("SELECT id::text FROM swarm_tasks FOR UPDATE"))
        assert row.scalar_one() == locked
        assert await asyncio.wait_for(worker._publish_retryable_outbox(options, 1), 10) == 1
        assert [item["task_id"] for item in world.redis.stream] == [free]
    assert await worker._publish_retryable_outbox(options, 1) == 1
    assert await worker._publish_retryable_outbox(options, 1) == 0
    assert [item["task_id"] for item in world.redis.stream] == [free, locked]


@pytest.mark.parametrize("graph", ["project", "puppeteer"])
async def test_parent_start_is_exclusive_in_the_owning_tenant(world: World, graph: str) -> None:
    from nexus_api.middleware.security import org_id_var

    async def worker_actor() -> dict[str, Any]:
        org_id_var.set("org-a")
        return {"sub": "service:worker", "org_id": "org-a", "roles": ["worker", "service"]}

    fastapi_app.dependency_overrides[get_current_user] = worker_actor
    parents = []
    for org in ("org-a", "org-b"):
        async with tenant_session(org) as db:
            task = SwarmTask(
                description="fixture",
                graph_type=graph,
                org_id=org,
                status="queued",
                payload={"kept": True},
            )
            db.add(task)
            await db.flush()
            parents.append(str(task.id))

    async def claim(task_id: str) -> int:
        response = await world.api.patch(
            f"/api/v1/swarms/tasks/{task_id}",
            json={"action": "start_once", "graph_type": graph},
        )
        return response.status_code

    assert await claim(parents[1]) == 404
    racing = await asyncio.gather(claim(parents[0]), claim(parents[0]))
    assert sorted(racing) == [200, 409]
    assert await claim(parents[0]) == 409
    for org in ("org-a", "org-b"):
        async with tenant_session(org) as db:
            row = (await db.execute(sa.select(SwarmTask))).scalar_one()
            assert row.org_id == org and row.payload == {"kept": True}
            assert row.status == ("running" if org == "org-a" else "queued")
            assert (row.started_at is not None) == (org == "org-a")
            assert row.completed_at is None
            assert not await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger"))
            assert not await db.scalar(sa.text("SELECT count(*) FROM swarm_task_outbox"))
    assert not world.redis.stream


@pytest.mark.parametrize("graph", ["project", "puppeteer"])
@pytest.mark.parametrize(
    "outcome", ["completed", "failed", "cancelled", "lost_reply", "cancel_parent", "raced_cancel"]
)
async def test_scoped_worker_observes_exactly_one_child(
    world: World, monkeypatch: pytest.MonkeyPatch, graph: str, outcome: str
) -> None:
    """Use real routes, auth and strict PG policies. The worker and ledger stay synthetic."""
    import time

    from nexus_api.config import get_settings
    from nexus_api.routers.swarms import _DISPATCH_COMPUTE_TOKEN_COST
    from selva_workers import child_tasks

    # Exercise a tenant-owned queued project without granting the external
    # protocol an account for child spending.
    org = "org-a"
    if graph == "project":
        async with tenant_session(org) as db:
            parent = SwarmTask(description="Fixture", graph_type=graph, org_id=org, status="queued")
            db.add(parent)
            await db.flush()
            parent_id = str(parent.id)
    else:
        await _post(
            world, "/api/v1/swarms/dispatch", {"graph_type": graph, "description": "Fixture"}
        )
        envelope = world.redis.stream.pop()
        assert envelope["org_id"] == org and envelope["graph_type"] == graph
        parent_id = envelope["task_id"]
    token = uuid.uuid4().hex
    fastapi_app.dependency_overrides.pop(get_current_user)
    monkeypatch.setenv("DEV_AUTH_BYPASS", "false")
    monkeypatch.setenv("WORKER_API_TOKEN", token)
    monkeypatch.setenv("NEXUS_API_URL", "http://test")
    monkeypatch.setattr(child_tasks, "POLL_DELAY", 0)
    monkeypatch.setattr(child_tasks, "MAX_POLLS", 2)
    mock_cache = SimpleNamespace(execute_with_retry=AsyncMock(return_value=None))
    monkeypatch.setattr("selva_redis_pool.get_redis_pool", lambda **_: mock_cache)
    status_updates = []
    posts = []
    # API conftest pins a shared settings instance. Use the real worker
    # authentication path in this test and restore the fixture afterwards.
    monkeypatch.setattr(get_settings(), "dev_auth_bypass", False)
    monkeypatch.setattr(get_settings(), "worker_api_token", token)
    proof = {
        "research_evidence": {"search": "web", "synthesis": "llm", "report": "llm"},
        "source_count": 1,
        "sources": [{"title": "Fixture", "url": "https://fixture.invalid/item"}],
        "executive_summary": "Fixture",
        "detailed_findings": "Fixture",
    }
    make_client = httpx.AsyncClient

    class Transport(httpx.ASGITransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            # No identity overrides on worker calls and no caller token forwarding.
            if outcome == "raced_cancel" and request.method == "POST":
                await update(parent_id, "cancelled")
            response = await super().handle_async_request(request)
            if request.method == "POST" and request.url.path.endswith("/dispatch"):
                posts.append(response.status_code)
                if outcome == "lost_reply":
                    await response.aclose()
                    raise httpx.ReadTimeout("Write response lost")
            return response

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: make_client(transport=Transport(app=fastapi_app), **kw)
    )
    assert not await child_tasks.claim_parent(parent_id, "org-b", graph)
    assert await child_tasks.claim_parent(parent_id, org, graph)
    assert not await child_tasks.claim_parent(parent_id, org, graph)
    async with tenant_session(org) as db:
        ledger_before = await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger"))
    headers = {"Authorization": f"Bearer {token}", "X-Selva-Tenant-Org": org}

    async def update(task_id: str, status: str) -> None:
        resp = await world.api.patch(
            f"/api/v1/swarms/tasks/{task_id}",
            headers=headers,
            json={"status": status, "result": proof if status == "completed" else {}},
        )
        assert resp.status_code == 200
        status_updates.append(status)

    if outcome == "cancel_parent":
        await update(parent_id, "cancelled")
    # Deliver the child result only after its actual queued message exists.
    real_sleep = asyncio.sleep

    async def finish(delay: float) -> None:
        if delay == 0 and world.redis.stream and not status_updates and outcome != "lost_reply":
            child = child_tasks.ChildDelivery.parse(world.redis.stream[0])
            assert child is not None
            if outcome == "cancelled":
                await update(child.task_id, outcome)
            else:
                # The worker cannot record success before it claims the actual slot.
                shortcut = await world.api.patch(
                    f"/api/v1/swarms/tasks/{child.task_id}",
                    headers=headers,
                    json={"status": "completed", "result": proof},
                )
                assert shortcut.status_code == 409
                assert await child.claim()
                await child.finish(outcome, proof if outcome == "completed" else {})
                assert not await child.claim(recovered=True)
                status_updates.append(outcome)
        await real_sleep(delay)

    # A local poll delay, leaving FastAPI and database scheduling unchanged.
    monkeypatch.setattr(
        child_tasks, "asyncio", SimpleNamespace(timeout=asyncio.timeout, sleep=finish)
    )
    state = {
        "task_id": parent_id,
        "org_id": org,
        "children_claimed": True,
        "child_deadline": time.monotonic() + 30,
    }
    plan = {"graph_type": "research", "description": "Synthetic child"}
    work = child_tasks.run_child(state, graph, plan, 0)
    if outcome == "completed":
        receipt = await work
        assert receipt["result"] == proof and receipt["task_id"] == world.redis.stream[0]["task_id"]
    else:
        with pytest.raises(child_tasks.ChildUnconfirmedError):
            await work
    assert not await child_tasks.claim_parent(parent_id, org, graph)
    expected = 0 if outcome in ("cancel_parent", "raced_cancel") else 1
    assert posts == ([409] if outcome == "raced_cancel" else [201] * expected)
    if not expected:
        late = await world.api.patch(
            f"/api/v1/swarms/tasks/{parent_id}", headers=headers, json={"status": "failed"}
        )
        assert late.status_code == 409
        assert (await world.task())["status"] == "cancelled"
    if outcome == "completed":
        summary = {
            "summary": "Fixture",
            "completed_count": 1,
            "child_task_ids": [receipt["task_id"]],
        }
        # The API must reject the wrong tenant and the wrong child, then
        # acknowledge exactly one committed result for the correct slot.
        for tenant, job in (("org-b", receipt["task_id"]), (org, parent_id)):
            with pytest.raises(child_tasks.ChildUnconfirmedError):
                await child_tasks.finish_parent(
                    parent_id, tenant, graph, "completed", {**summary, "child_task_ids": [job]}
                )
        await child_tasks.finish_parent(parent_id, org, graph, "completed", summary)
        with pytest.raises(child_tasks.ChildUnconfirmedError):
            await child_tasks.finish_parent(parent_id, org, graph, "completed", summary)
    elif not expected:
        with pytest.raises(child_tasks.ChildUnconfirmedError):
            await child_tasks.finish_parent(parent_id, org, graph, "failed", {"error": "fixture"})
    elif outcome != "lost_reply":
        await child_tasks.finish_parent(parent_id, org, graph, "failed", {"error": "fixture"})
    assert len(world.redis.stream) == expected
    if expected:
        assert world.redis.stream[0]["org_id"] == org
        assert "user_jwt" not in world.redis.stream[0]
    async with tenant_session(org) as db:
        tasks = (await db.execute(sa.select(SwarmTask))).scalars().all()
        assert len(tasks) == 1 + expected
        children = [t for t in tasks if str(t.parent_task_id) == parent_id]
        assert len(children) == expected
        if children:
            assert children[0].status == ("queued" if outcome == "lost_reply" else outcome)
        amounts = (
            (
                await db.execute(
                    sa.text("SELECT amount FROM compute_token_ledger WHERE task_id=:task_id"),
                    {"task_id": children[0].id},
                )
            )
            .scalars()
            .all()
            if children
            else []
        )
        assert amounts == [_DISPATCH_COMPUTE_TOKEN_COST] * expected
        assert (
            await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger"))
            == ledger_before + expected
        )
    async with tenant_session("org-b") as db:
        assert not await db.scalar(sa.text("SELECT count(*) FROM swarm_tasks"))
        assert not await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger"))


async def test_worker_duplicate_slot_is_blocked_even_on_cache_miss(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nexus_api.middleware.security import org_id_var

    async def actor() -> dict[str, Any]:
        org_id_var.set("org-a")
        return {"sub": "service:worker", "org_id": "org-a", "roles": ["worker", "service"]}

    fastapi_app.dependency_overrides[get_current_user] = actor
    cache = SimpleNamespace(execute_with_retry=AsyncMock(return_value=None))
    monkeypatch.setattr("selva_redis_pool.get_redis_pool", lambda **_: cache)
    async with tenant_session("org-a") as db:
        parent = SwarmTask(
            description="Fixture", graph_type="project", org_id="org-a", status="queued"
        )
        db.add(parent)
        await db.flush()
        parent_id = str(parent.id)
    response = await world.api.patch(
        f"/api/v1/swarms/tasks/{parent_id}", json={"action": "start_once", "graph_type": "project"}
    )
    assert response.status_code == 200

    async def dispatch() -> int:
        response = await world.api.post(
            "/api/v1/swarms/dispatch",
            headers={"Idempotency-Key": f"selva-child:{parent_id}:0"},
            json={"graph_type": "research", "parent_task_id": parent_id, "description": "Fixture"},
        )
        return response.status_code

    statuses = await asyncio.gather(dispatch(), dispatch())
    assert sorted(statuses) == [201, 409]
    assert await dispatch() == 409
    async with tenant_session("org-a") as db:
        assert await db.scalar(sa.text("SELECT count(*) FROM swarm_tasks")) == 2
        assert await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger")) == 1
        assert await db.scalar(sa.text("SELECT count(*) FROM swarm_task_outbox")) == 1
        child_id = await db.scalar(
            sa.select(SwarmTask.id).where(SwarmTask.parent_task_id == uuid.UUID(parent_id))
        )
    assert len(world.redis.stream) == 1

    async def claim_child() -> int:
        reply = await world.api.patch(
            f"/api/v1/swarms/tasks/{child_id}",
            json={
                "action": "start_once",
                "graph_type": "research",
                "idempotency_key": f"selva-child:{parent_id}:0",
            },
        )
        return reply.status_code

    assert sorted(await asyncio.gather(claim_child(), claim_child())) == [200, 409]
    assert await claim_child() == 409
    async with tenant_session("org-a") as db:
        child = await db.get(SwarmTask, child_id)
        assert child is not None and child.status == "running" and child.started_at is not None
        assert await db.scalar(sa.text("SELECT count(*) FROM compute_token_ledger")) == 1
    assert len(world.redis.stream) == 1
