"""Schedules and queued posts from the API to the worker's jobs, on Postgres.

The API writes through SQLAlchemy and the worker reads with raw SQL, so these
cases run both against one real database, with the posting tools replaced by a
recorder. They run when ``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway
database reachable as a role that can create schemas (CI's test-nexus-api job sets
it); each test creates its own schema and drops it.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from nexus_api.auth import get_current_user
from nexus_api.database import get_db
from nexus_api.main import app
from nexus_api.models import Schedule, ScheduledAction, ScheduledActionRow

_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")

_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
_MIGRATIONS = (
    "0031_add_scheduled_actions.py",
    "0045_add_schedules.py",
    "0047_add_schedule_approval.py",
)
ADMIN = {"sub": "admin-a", "roles": [], "org_id": "org-a", "org_roles": ["admin"]}
POST = {"platform": "bluesky", "text": "hello"}


def _migrate(conn: sa.Connection, filename: str) -> None:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(conn)):
        module.upgrade()


@dataclass
class World:
    """One schema shared by the API and the worker, plus the posts sent."""

    engine: AsyncEngine
    api: httpx.AsyncClient
    sent: list[str] = field(default_factory=list)

    async def add(self, *rows: Any) -> None:
        async with AsyncSession(self.engine) as db:
            db.add_all(rows)
            await db.commit()

    async def tick(self) -> dict[str, Any]:
        """One pass of the worker: queue what is due, then send what is approved."""
        from selva_workers.jobs import schedule_materializer, social_post_executor

        summary = await schedule_materializer.run()
        drained = await social_post_executor.run()
        assert drained["errors"] == []
        return summary

    async def rewind(self) -> None:
        """Make every schedule due again, as if a minute had passed."""
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.text("UPDATE schedules SET last_run_at = last_run_at - interval '1 minute'")
            )

    async def queue(self) -> list[tuple[Any, ...]]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                sa.text(
                    "SELECT org_id, status, hitl_status, payload->>'text' "
                    "FROM scheduled_actions ORDER BY created_at, id"
                )
            )
            return [tuple(row) for row in rows]


@pytest.fixture
async def world(
    client: httpx.AsyncClient, auth_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[World, None]:
    from selva_workers.jobs import schedule_materializer, social_post_executor

    base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    schema = f"schedules_{uuid.uuid4().hex[:12]}"
    owner = create_async_engine(base, poolclass=NullPool)
    engine = create_async_engine(
        base, poolclass=NullPool, connect_args={"server_settings": {"search_path": schema}}
    )
    client.headers.update(auth_headers)
    state = World(engine=engine, api=client)

    async def _get_db() -> AsyncGenerator[AsyncSession, None]:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    class _Recorder:
        async def execute(self, **kwargs: Any) -> Any:
            state.sent.append(kwargs["text"])
            return SimpleNamespace(success=True, error=None)

    worker_url = base.set(
        drivername="postgresql", query={"options": f"-csearch_path={schema}"}
    ).render_as_string(hide_password=False)
    for job in (schedule_materializer, social_post_executor):
        monkeypatch.setattr(job, "_get_database_url", lambda: worker_url)
    monkeypatch.setattr(social_post_executor, "_emit_dispatch_event", AsyncMock())
    monkeypatch.setattr(
        "selva_tools.get_tool_registry", lambda: SimpleNamespace(get=lambda name: _Recorder())
    )
    # The audit event has its own table and tests; this schema holds the queue.
    monkeypatch.setattr("nexus_api.routers.events.emit_event_db", AsyncMock())
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: ADMIN
    try:
        async with owner.begin() as conn:
            await conn.execute(sa.text(f"CREATE SCHEMA {schema}"))
        async with engine.begin() as conn:
            for filename in _MIGRATIONS:
                await conn.run_sync(_migrate, filename)
        yield state
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()
        async with owner.begin() as conn:
            await conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await owner.dispose()


def _schedule(**change: Any) -> Schedule:
    """A stored, approved schedule that is always due, written past the API."""
    values = {
        "user_id": "u",
        "org_id": "org-a",
        "cron_expr": "* * * * *",
        "action": ScheduledAction.SOCIAL_POST,
        "payload": POST,
        "hitl_status": "approved",
        **change,
    }
    return Schedule(**values)


async def _create(world: World, text: str = "hello") -> str:
    resp = await world.api.post(
        "/api/v1/schedules/",
        json={
            "cron_expr": "* * * * *",
            "action": "social_post",
            "payload": {**POST, "text": text},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _decide(world: World, schedule_id: str, decision: str) -> None:
    resp = await world.api.patch(
        f"/api/v1/schedules/{schedule_id}/hitl", json={"decision": decision}
    )
    assert resp.status_code == 200, resp.text


async def test_one_approval_covers_every_run_until_it_is_denied(world: World) -> None:
    schedule_id = await _create(world)
    summary = await world.tick()
    assert (summary["examined"], world.sent) == (0, [])

    await _decide(world, schedule_id, "approved")
    for posts in (1, 2):
        summary = await world.tick()
        assert summary == {"examined": 1, "materialized": 1, "skipped": 0, "errors": []}
        assert world.sent == ["hello"] * posts
        await world.rewind()

    await _decide(world, schedule_id, "denied")
    await world.tick()
    assert world.sent == ["hello"] * 2


@pytest.mark.parametrize("stop", ["deny", "cancel"])
async def test_stopping_a_schedule_stops_a_post_waiting_to_be_retried(
    world: World, stop: str
) -> None:
    schedule_id = await _create(world)
    await _decide(world, schedule_id, "approved")
    async with world.engine.begin() as conn:
        await conn.execute(
            sa.text(
                "INSERT INTO scheduled_actions (id, action_type, scheduled_for, payload,"
                " hitl_status, org_id) VALUES (gen_random_uuid(), 'social_post', NOW(),"
                " jsonb_build_object('platform', 'bluesky', 'text', 'retry',"
                " 'materialized_from_schedule', CAST(:id AS text)), 'approved', 'org-a')"
            ),
            {"id": schedule_id},
        )
    if stop == "deny":
        await _decide(world, schedule_id, "denied")
    else:
        assert (await world.api.delete(f"/api/v1/schedules/{schedule_id}")).status_code == 204
    await world.tick()
    assert world.sent == []
    assert await world.queue() == [("org-a", "failed", "denied", "retry")]


async def test_a_bad_row_is_skipped_and_the_others_run(world: World) -> None:
    bad = [
        _schedule(cron_expr="a b c d e"),
        _schedule(cron_expr="* * *"),
        _schedule(org_id=""),
        _schedule(payload={"text": "no platform"}),
        _schedule(payload=["not", "a", "post"]),
        _schedule(payload={**POST, "max_retries": "many"}),
        _schedule(payload={**POST, "persona_id": "p" * 65}),  # refused by the database itself
    ]
    await world.add(*bad[:4], _schedule(), *bad[4:], _schedule(org_id="org-b"))

    summary = await world.tick()
    assert (summary["materialized"], summary["skipped"]) == (2, len(bad))
    assert len(summary["errors"]) == len(bad)
    assert world.sent == ["hello", "hello"]
    assert {org for org, *_ in await world.queue()} == {"org-a", "org-b"}


async def test_the_retry_limit_comes_from_the_payload(world: World) -> None:
    await world.add(_schedule(), _schedule(payload={**POST, "max_retries": 0}))
    await world.tick()
    async with world.engine.connect() as conn:
        limits = await conn.execute(sa.text("SELECT max_retries FROM scheduled_actions"))
    assert sorted(limits.scalars()) == [0, 3]


async def test_the_payload_does_not_decide_organization_or_approval(world: World) -> None:
    claims = {"org_id": "org-b", "hitl_status": "approved", "playbook_id": "p"}
    await world.add(
        *(
            _schedule(payload={**POST, **claims}, hitl_status=state)
            for state in ("pending", "denied")
        )
    )
    await world.tick()
    assert world.sent == []

    schedule_id = await _create(world, "mine")
    await _decide(world, schedule_id, "approved")
    await world.tick()
    assert await world.queue() == [("org-a", "completed", "approved", "mine")]


async def test_only_approved_posts_are_sent(world: World) -> None:
    due = datetime.now(UTC) - timedelta(minutes=1)
    states: list[tuple[str | None, str | None]] = [
        (None, None),
        (None, "pending"),
        (None, "denied"),
        ("p", None),
        ("p", "pending"),
        (None, "approved"),
        ("p", "approved"),
    ]
    await world.add(
        *(
            ScheduledActionRow(
                action_type="social_post",
                scheduled_for=due,
                payload={"platform": "bluesky", "text": f"{playbook}/{hitl}"},
                playbook_id=playbook,
                hitl_status=hitl,
                org_id="org-a",
            )
            for playbook, hitl in states
        )
    )
    await world.tick()
    assert sorted(world.sent) == ["None/approved", "p/approved"]


async def test_a_one_off_post_is_sent_after_approval(world: World) -> None:
    resp = await world.api.post(
        "/api/v1/scheduled-actions/",
        json={
            "scheduled_for": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            "payload": {"platform": "bluesky", "text": "once"},
        },
    )
    assert resp.status_code == 201, resp.text
    await world.tick()
    assert world.sent == []

    approve = await world.api.patch(
        f"/api/v1/scheduled-actions/{resp.json()['id']}/hitl", json={"decision": "approved"}
    )
    assert approve.status_code == 200, approve.text
    await world.tick()
    assert world.sent == ["once"]


async def test_0047_puts_posts_without_an_approval_state_up_for_approval(world: World) -> None:
    await world.add(
        *(
            ScheduledActionRow(
                action_type="social_post",
                scheduled_for=datetime.now(UTC),
                payload={"platform": "bluesky", "text": text},
                status=status,
                hitl_status=hitl,
                org_id="org-a",
            )
            for text, status, hitl in (
                ("waiting", "pending", None),
                ("approved", "pending", "approved"),
                ("sent", "completed", None),
            )
        )
    )
    async with world.engine.begin() as conn:
        await conn.run_sync(_migrate, _MIGRATIONS[-1])
    assert {(text, hitl) for _, _, hitl, text in await world.queue()} == {
        ("waiting", "pending"),
        ("approved", "approved"),
        ("sent", None),
    }
