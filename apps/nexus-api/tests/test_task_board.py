"""Tests for the task board endpoint GET /api/v1/swarms/tasks/board."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from nexus_api.models import Agent, SwarmTask, TaskEvent

# The dev auth bypass returns org_id="dev-org".
DEV_ORG = "dev-org"
OTHER_ORG = "other-org"

# Work-management states of a card. The runtime status is a separate field.
BOARD_COLUMNS = ("todo", "in_progress", "review", "done", "blocked")


async def _seed_agent(db_session, *, name: str = "Coder-Alpha", org_id: str = DEV_ORG) -> Agent:
    """Insert an agent and return it with a refreshed id."""
    agent = Agent(name=name, role="coder", status="idle", org_id=org_id)
    db_session.add(agent)
    await db_session.flush()
    await db_session.refresh(agent)
    return agent


async def _seed_task(
    db_session,
    *,
    description: str = "Task",
    graph_type: str = "coding",
    status: str = "queued",
    kanban_status: str = "todo",
    org_id: str = DEV_ORG,
    assigned_agent_ids: list[str] | None = None,
    created_at: datetime | None = None,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> SwarmTask:
    """Insert a SwarmTask with explicit field overrides."""
    task = SwarmTask(
        description=description,
        graph_type=graph_type,
        status=status,
        kanban_status=kanban_status,
        org_id=org_id,
        assigned_agent_ids=assigned_agent_ids or [],
    )
    if created_at is not None:
        task.created_at = created_at
    if started_at is not None:
        task.started_at = started_at
    if completed_at is not None:
        task.completed_at = completed_at
    db_session.add(task)
    await db_session.flush()
    await db_session.refresh(task)
    return task


async def _seed_event(
    db_session,
    *,
    task_id: uuid.UUID,
    duration_ms: int = 100,
    token_count: int = 50,
) -> TaskEvent:
    """Insert a TaskEvent linked to a task."""
    event = TaskEvent(
        task_id=task_id,
        event_type="node.completed",
        event_category="task",
        duration_ms=duration_ms,
        token_count=token_count,
        org_id=DEV_ORG,
    )
    db_session.add(event)
    await db_session.flush()
    await db_session.refresh(event)
    return event


@pytest.mark.asyncio
class TestTaskBoard:
    """GET /api/v1/swarms/tasks/board returns a kanban-style board response."""

    async def test_returns_200_with_columns_and_totals(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
    ) -> None:
        """Empty board returns 200 with all five columns and zero totals."""
        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        assert resp.status_code == 200
        body = resp.json()
        assert body["columns"] == dict.fromkeys(BOARD_COLUMNS, [])
        assert body["totals"] == dict.fromkeys(BOARD_COLUMNS, 0)

    async def test_response_has_the_five_board_columns(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
    ) -> None:
        """The board always has every work-management column, empty or not."""
        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        columns = resp.json()["columns"]
        assert set(columns.keys()) == set(BOARD_COLUMNS)

    async def test_task_board_item_has_required_fields(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """Each item in a column contains all TaskBoardItem fields."""
        await _seed_task(
            db_session,
            description="Field check",
            status="running",
            kanban_status="in_progress",
        )
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        items = resp.json()["columns"]["in_progress"]
        assert len(items) == 1
        item = items[0]

        required_keys = {
            "id",
            "description",
            "graph_type",
            "status",
            "kanban_status",
            "agent_names",
            "created_at",
            "started_at",
            "completed_at",
            "duration_ms",
            "total_tokens",
            "event_count",
        }
        assert required_keys.issubset(item.keys())
        assert item["description"] == "Field check"
        assert item["status"] == "running"
        assert item["graph_type"] == "coding"

    async def test_totals_match_column_counts(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """The totals dict mirrors the length of each column list."""
        for description, kanban_status in (
            ("T1", "todo"),
            ("T2", "todo"),
            ("P1", "in_progress"),
            ("R1", "review"),
            ("D1", "done"),
            ("D2", "done"),
            ("B1", "blocked"),
        ):
            await _seed_task(db_session, description=description, kanban_status=kanban_status)
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)
        body = resp.json()

        for col_name, items in body["columns"].items():
            assert body["totals"][col_name] == len(items), (
                f"totals[{col_name}]={body['totals'][col_name]} != len(items)={len(items)}"
            )

        assert body["totals"] == {
            "todo": 2,
            "in_progress": 1,
            "review": 1,
            "done": 2,
            "blocked": 1,
        }

    @pytest.mark.parametrize(
        ("runtime_status", "column"),
        [
            ("running", "in_progress"),
            ("completed", "done"),
            ("failed", "blocked"),
            ("cancelled", "blocked"),
        ],
    )
    async def test_runtime_status_decides_the_column(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
        runtime_status: str,
        column: str,
    ) -> None:
        """A worker reporting a status moves the card out of the column it was in."""
        task = await _seed_task(db_session, kanban_status="review")
        await db_session.commit()

        resp = await client.patch(
            f"/api/v1/swarms/tasks/{task.id}",
            json={"status": runtime_status},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)
        columns = resp.json()["columns"]
        assert [name for name, items in columns.items() if items] == [column]

    async def test_agent_names_resolved_from_ids(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """Agent UUIDs in assigned_agent_ids are resolved to human-readable names."""
        agent = await _seed_agent(db_session, name="Coder-Alpha")
        await _seed_task(
            db_session,
            description="Named task",
            kanban_status="in_progress",
            assigned_agent_ids=[str(agent.id)],
        )
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        items = resp.json()["columns"]["in_progress"]
        assert len(items) == 1
        assert "Coder-Alpha" in items[0]["agent_names"]

    async def test_event_aggregates_included(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """TaskEvent aggregates (duration_ms, total_tokens, event_count) appear on items."""
        task = await _seed_task(db_session, description="Evented task", kanban_status="done")
        await _seed_event(db_session, task_id=task.id, duration_ms=200, token_count=100)
        await _seed_event(db_session, task_id=task.id, duration_ms=300, token_count=150)
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        items = resp.json()["columns"]["done"]
        assert len(items) == 1
        item = items[0]

        assert item["event_count"] == 2
        assert item["duration_ms"] == 500
        assert item["total_tokens"] == 250

    async def test_tasks_ordered_by_created_at_descending(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """Within a column, tasks appear newest-first (created_at DESC)."""
        now = datetime.now(UTC)
        await _seed_task(
            db_session,
            description="Old task",
            status="queued",
            created_at=now - timedelta(hours=2),
        )
        await _seed_task(
            db_session,
            description="New task",
            status="queued",
            created_at=now,
        )
        await _seed_task(
            db_session,
            description="Mid task",
            status="queued",
            created_at=now - timedelta(hours=1),
        )
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)

        items = resp.json()["columns"]["todo"]
        descriptions = [item["description"] for item in items]
        assert descriptions == ["New task", "Mid task", "Old task"]

    async def test_board_respects_org_id_tenant_scoping(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict[str, str],
        db_session,
    ) -> None:
        """Tasks from a different org_id are invisible to the current tenant."""
        await _seed_task(db_session, description="My task", org_id=DEV_ORG)
        await _seed_task(db_session, description="Their task", org_id=OTHER_ORG)
        await db_session.commit()

        resp = await client.get("/api/v1/swarms/tasks/board", headers=auth_headers)
        body = resp.json()

        # The dev auth bypass yields org_id="dev-org", so only that task is visible.
        all_descriptions: list[str] = []
        for items in body["columns"].values():
            all_descriptions.extend(item["description"] for item in items)

        assert "My task" in all_descriptions
        assert "Their task" not in all_descriptions
        assert body["totals"]["todo"] == 1
