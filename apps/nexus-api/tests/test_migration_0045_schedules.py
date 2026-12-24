"""Migrations 0045 and 0047 give the ``schedules`` table the model expects.

The table was missing from every migration, so the worker's materializer
failed on each tick; 0047 adds the organization and the approval. The SQLite
tests cover the shape; ``TestOnPostgres`` runs the migrations, a write through
the model and the worker's own job on a real Postgres. It runs when
``SELVA_RLS_TEST_DATABASE_URL`` names a throwaway database reachable as a role
that can create roles (CI's test-nexus-api job sets it), and it creates its own schema
and login role and drops both.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from nexus_api.models import Schedule, ScheduledAction

_VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
_FILE = "0045_add_schedules.py"
_APPROVAL_FILE = "0047_add_schedule_approval.py"


def _load(filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_migration_{filename}", _VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(conn: sa.Connection, filename: str, step: str = "upgrade") -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(_load(filename), step)()


def test_chain_links_0045_after_0044() -> None:
    m = _load(_FILE)
    assert m.revision == "0045"
    assert m.down_revision == "0044"
    approval = _load(_APPROVAL_FILE)
    assert (approval.revision, approval.down_revision) == ("0047", "0046")


def test_creates_the_model_columns_and_reruns_safely() -> None:
    engine = sa.create_engine("sqlite://")
    for _ in range(2):
        with engine.begin() as conn:
            _run(conn, _FILE)
            _run(conn, _APPROVAL_FILE)

    inspector = sa.inspect(engine)
    created = {c["name"]: c["nullable"] for c in inspector.get_columns("schedules")}
    assert created == {c.name: c.nullable for c in Schedule.__table__.columns}
    assert {ix["name"] for ix in inspector.get_indexes("schedules")} == {
        ix.name for ix in Schedule.__table__.indexes
    }

    with engine.begin() as conn:
        _run(conn, _APPROVAL_FILE, "downgrade")
        columns = {c["name"] for c in sa.inspect(conn).get_columns("schedules")}
        assert not columns & {"org_id", "hitl_status", "hitl_decided_by", "hitl_decided_at"}
        _run(conn, _FILE, "downgrade")
    assert "schedules" not in sa.inspect(engine).get_table_names()


@pytest.mark.parametrize("action", list(ScheduledAction))
async def test_action_is_stored_as_its_value(
    db_session: AsyncSession, action: ScheduledAction
) -> None:
    row = Schedule(user_id="u", org_id="o", cron_expr="0 9 * * 1", action=action)
    db_session.add(row)
    await db_session.commit()

    stored = await db_session.execute(
        sa.text("SELECT action FROM schedules WHERE id = :id"), {"id": row.id}
    )
    assert stored.scalar_one() == action.value
    await db_session.refresh(row)
    assert row.action is action


_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")


@pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")
class TestOnPostgres:
    async def test_a_saved_schedule_reaches_the_worker_queue(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from selva_workers.jobs import schedule_materializer

        base = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
        schema = role = f"schedules_{uuid.uuid4().hex[:12]}"
        password = uuid.uuid4().hex
        owner = create_async_engine(base, poolclass=NullPool)
        try:
            # The app role runs the migrations in production, so it owns the table.
            async with owner.begin() as conn:
                await conn.execute(
                    sa.text(
                        f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS"
                    )
                )
                await conn.execute(sa.text(f"GRANT {role} TO CURRENT_USER"))
                await conn.execute(sa.text(f"CREATE SCHEMA {schema} AUTHORIZATION {role}"))

            app_url = base.set(username=role, password=password)
            app = create_async_engine(
                app_url,
                poolclass=NullPool,
                connect_args={"server_settings": {"search_path": schema}},
            )
            async with app.begin() as conn:
                await conn.run_sync(_run, "0031_add_scheduled_actions.py")
                for _ in range(2):  # a re-run is a no-op
                    await conn.run_sync(_run, _FILE)
                    await conn.run_sync(_run, _APPROVAL_FILE)

            async with AsyncSession(app, expire_on_commit=False) as db:
                post = Schedule(
                    user_id="u",
                    org_id="org-a",
                    cron_expr="* * * * *",
                    action=ScheduledAction.SOCIAL_POST,
                    payload={"platform": "bluesky", "text": "hi"},
                    hitl_status="approved",
                )
                other = Schedule(
                    user_id="u",
                    org_id="org-a",
                    cron_expr="* * * * *",
                    action=ScheduledAction.SKILL_REFINE,
                    hitl_status="approved",
                )
                db.add_all([post, other])
                await db.commit()
                post_id, other_id = post.id, other.id

            worker_url = app_url.set(
                drivername="postgresql", query={"options": f"-csearch_path={schema}"}
            ).render_as_string(hide_password=False)
            monkeypatch.setattr(schedule_materializer, "_get_database_url", lambda: worker_url)
            summary = await schedule_materializer.run()

            assert summary["errors"] == []
            assert (summary["examined"], summary["materialized"]) == (1, 1)
            async with app.connect() as conn:
                queued = (
                    await conn.execute(
                        sa.text(
                            "SELECT org_id, status, payload->>'materialized_from_schedule' "
                            "FROM scheduled_actions"
                        )
                    )
                ).all()
                ran = dict(
                    (await conn.execute(sa.text("SELECT id, last_run_at FROM schedules"))).all()
                )
            assert [tuple(row) for row in queued] == [("org-a", "pending", post_id)]
            assert ran[post_id] is not None
            assert ran[other_id] is None
            await app.dispose()
        finally:
            async with owner.begin() as conn:
                await conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
                await conn.execute(sa.text(f"DROP ROLE IF EXISTS {role}"))
            await owner.dispose()
