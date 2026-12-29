"""The existing task is the sole authority for a terminal A2A status."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from selva_a2a import server
from selva_a2a.schema import TaskResponse, TaskStatus


@pytest.fixture
def ticks(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(server, "asyncio", SimpleNamespace(sleep=sleep))
    return sleep


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["cancelled", "completed", "failed"])
async def test_observed_terminal_state_ends_immediately(status: str, ticks: AsyncMock) -> None:
    response = TaskResponse.model_validate({"task_id": "existing", "status": status})
    read = AsyncMock(return_value=response)
    events = [event async for event in server._status_events("existing", read)]
    assert len(events) == 1
    assert json.loads(events[0].removeprefix("data: ")) == response.model_dump(mode="json")
    assert TaskStatus(status).value == status
    ticks.assert_awaited_once_with(5)
    read.assert_awaited_once_with("existing")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["pending", "running", "unknown", "interrupted"])
async def test_observation_budget_never_invents_an_outcome(state: str, ticks: AsyncMock) -> None:
    unavailable = RuntimeError("unavailable")
    if state == "unknown":
        read = AsyncMock(side_effect=unavailable)
    elif state == "interrupted":
        seen = TaskResponse(task_id="existing", status=TaskStatus.RUNNING)
        read = AsyncMock(side_effect=[seen] + [unavailable] * 59)
    else:
        read = AsyncMock(return_value=TaskResponse(task_id="existing", status=TaskStatus(state)))
    events = [event async for event in server._status_events("existing", read)]
    assert ticks.await_count == read.await_count == 60
    rows = [json.loads(event.removeprefix("data: ")) for event in events]
    if state == "unknown":
        assert rows == []
    elif state == "interrupted":
        assert [row["status"] for row in rows] == ["running"]
    else:
        assert [row["status"] for row in rows] == [state] * 60
    assert all(row["task_id"] == "existing" and row["error"] is None for row in rows)


@pytest.mark.parametrize("state", ["missing", "other", "unavailable", "running", "cancelled"])
def test_subscribe_observes_one_submission(state: str, ticks: AsyncMock) -> None:
    dispatch = AsyncMock(return_value="existing")
    response = {
        "missing": None,
        "other": TaskResponse(task_id="other", status=TaskStatus.COMPLETED),
        "unavailable": None,
        "running": TaskResponse(task_id="existing", status=TaskStatus.RUNNING),
        "cancelled": TaskResponse(task_id="existing", status=TaskStatus.CANCELLED),
    }
    read = AsyncMock(return_value=response[state])
    if state == "unavailable":
        read.side_effect = TimeoutError
    app = FastAPI()
    app.include_router(
        server.create_a2a_router(
            dispatch_task=dispatch,
            get_task_status=read,
            allow_anonymous_tasks=True,
        )
    )
    reply = TestClient(app).post(
        "/a2a/tasks/sendSubscribe",
        json={"description": "fixture", "graph_type": "research"},
    )
    assert reply.status_code == 200
    dispatch.assert_awaited_once()
    values = [json.loads(s[6:]) for s in reply.text.splitlines() if s.startswith("data: ")]
    assert values[0] == {"task_id": "existing", "status": "pending"}
    assert all(v["task_id"] == "existing" for v in values)
    expected = {"running": ["running"] * 60, "cancelled": ["cancelled"]}
    assert [v["status"] for v in values[1:]] == expected.get(state, [])
    assert ticks.await_count == read.await_count == (1 if state == "cancelled" else 60)


@pytest.mark.asyncio
async def test_poll_can_recover_before_the_observation_limit(ticks: AsyncMock) -> None:
    result = TaskResponse(task_id="existing", status=TaskStatus.COMPLETED)
    read = AsyncMock(side_effect=[None, TimeoutError(), result])
    events = [event async for event in server._status_events("existing", read)]
    assert [json.loads(line[6:]) for line in events] == [result.model_dump(mode="json")]
    assert ticks.await_count == read.await_count == 3


def test_subscription_without_lookup_stops_after_acknowledgement(ticks: AsyncMock) -> None:
    dispatch = AsyncMock(return_value="existing")
    app = FastAPI()
    app.include_router(server.create_a2a_router(dispatch_task=dispatch, allow_anonymous_tasks=True))
    reply = TestClient(app).post(
        "/a2a/tasks/sendSubscribe",
        json={"description": "fixture", "graph_type": "research"},
    )
    assert reply.status_code == 200
    assert json.loads(reply.text.removeprefix("data: ")) == {
        "task_id": "existing",
        "status": "pending",
    }
    ticks.assert_not_awaited()
    dispatch.assert_awaited_once()


def test_poll_rejects_a_response_for_a_different_task() -> None:
    read = AsyncMock(return_value=TaskResponse(task_id="other", status=TaskStatus.COMPLETED))
    app = FastAPI()
    app.include_router(server.create_a2a_router(get_task_status=read, allow_anonymous_tasks=True))
    reply = TestClient(app).get("/a2a/tasks/existing")
    assert reply.status_code == 502
    assert reply.json() == {"detail": "Internal status lookup error"}
    read.assert_awaited_once_with("existing")
