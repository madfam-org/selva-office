"""The first worker alone may start a parent that can dispatch child work."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from nexus_api.auth import get_current_user
from nexus_api.main import app
from nexus_api.models import ComputeTokenLedger, SwarmTask, SwarmTaskOutbox, TaskEvent


async def _task(db, *, graph="project", status="queued", dates=None, org="dev-org"):
    task = SwarmTask(
        description="fixture",
        graph_type=graph,
        org_id=org,
        payload={"kept": True},
        status=status,
        **(dates or {}),
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


def _worker(monkeypatch, org="dev-org"):
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: {"sub": "service:worker", "roles": ["service", "worker"], "org_id": org},
    )


async def _claim(client, auth_headers, task_id, graph="project", **other):
    return await client.patch(
        f"/api/v1/swarms/tasks/{task_id}",
        json={"action": "start_once", "graph_type": graph, **other},
        headers=auth_headers,
    )


@pytest.mark.parametrize("graph", ["project", "puppeteer"])
async def test_one_durable_start_no_charge_and_no_result(
    client, db_session, auth_headers, monkeypatch, graph
):
    _worker(monkeypatch)
    task = await _task(db_session, graph=graph)
    with patch("nexus_api.routers.swarms.get_redis_pool") as redis:
        first = await _claim(client, auth_headers, task.id, graph)
        assert first.status_code == 200
        reply = first.json()
        assert reply["id"] == str(task.id)
        assert reply["status"] == "running"
        assert reply["graph_type"] == graph
        assert reply["payload"] == {"kept": True}
        await db_session.refresh(task)
        assert task.started_at is not None
        assert task.completed_at is None
        original = task.started_at
        second = await _claim(client, auth_headers, task.id, graph)
        assert second.status_code == 409
        await db_session.refresh(task)
        assert task.status == "running"
        assert task.started_at == original
    redis.assert_not_called()
    for table in (ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None
    events = await db_session.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id))
    assert [e.event_type for e in events if e.event_type == "task.status_changed"] == [
        "task.status_changed"
    ]


@pytest.mark.parametrize(
    "status", ["pending", "backlog", "running", "completed", "failed", "cancelled"]
)
async def test_never_reopen_an_earlier_task(client, db_session, auth_headers, monkeypatch, status):
    _worker(monkeypatch)
    task = await _task(db_session, status=status)
    response = await _claim(client, auth_headers, task.id)
    assert response.status_code == 409
    await db_session.refresh(task)
    assert task.status == status and task.started_at is None
    assert task.payload == {"kept": True}


@pytest.mark.parametrize("date", ["started_at", "completed_at"])
async def test_stale_queued_with_timestamp_stays_closed(
    client, db_session, auth_headers, monkeypatch, date
):
    _worker(monkeypatch)
    task = await _task(db_session, dates={date: datetime.now(UTC)})
    response = await _claim(client, auth_headers, task.id)
    assert response.status_code == 409
    await db_session.refresh(task)
    assert task.status == "queued"


async def test_only_matching_worker_and_tenant_can_claim(
    client, db_session, auth_headers, monkeypatch
):
    task = await _task(db_session)
    assert (await _claim(client, auth_headers, task.id)).status_code == 403
    _worker(monkeypatch, "other")
    assert (await _claim(client, auth_headers, task.id)).status_code == 404
    _worker(monkeypatch)
    assert (await _claim(client, auth_headers, task.id, "puppeteer")).status_code == 409
    assert (await _claim(client, auth_headers, task.id, status="running")).status_code == 422
    assert (await _claim(client, auth_headers, task.id, "coding")).status_code == 422
    assert (await _claim(client, auth_headers, task.id, result={"ok": True})).status_code == 422
    await db_session.refresh(task)
    assert task.status == "queued" and task.started_at is None
    assert task.payload == {"kept": True}


async def test_other_kinds_never_become_parents(client, db_session, auth_headers, monkeypatch):
    _worker(monkeypatch)
    task = await _task(db_session, graph="sequential")
    assert (await _claim(client, auth_headers, task.id)).status_code == 409
    await db_session.refresh(task)
    assert task.status == "queued"


@pytest.mark.parametrize("location", ["header", "body"])
async def test_child_keys_are_reserved_before_budget(client, db_session, auth_headers, location):
    key = "selva-child:00000000-1111-2222-3333-000000000005:0"
    body = {"description": "fixture", "graph_type": "research"}
    headers = dict(auth_headers)
    if location == "header":
        headers["Idempotency-Key"] = key
    else:
        body["idempotency_key"] = key
    with (
        patch("selva_redis_pool.get_redis_pool") as cache,
        patch("nexus_api.routers.swarms.get_settings") as settings,
        patch("nexus_api.routers.swarms.get_redis_pool") as redis,
    ):
        cache.return_value.execute_with_retry = AsyncMock(return_value=None)
        reply = await client.post("/api/v1/swarms/dispatch", json=body, headers=headers)
    assert reply.status_code == 422
    settings.assert_not_called()
    redis.assert_not_called()
    for table in (ComputeTokenLedger, SwarmTaskOutbox, SwarmTask):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.parametrize("graph", ["research", "coding"])
async def test_server_marks_child_and_allows_one_start(
    client, db_session, auth_headers, monkeypatch, graph
):
    _worker(monkeypatch)
    parent = await _task(db_session)
    assert (await _claim(client, auth_headers, parent.id)).status_code == 200
    key = f"selva-child:{parent.id}:0"
    with (
        patch("selva_redis_pool.get_redis_pool") as cache,
        patch("nexus_api.routers.swarms.get_redis_pool") as redis,
    ):
        cache.return_value.execute_with_retry = AsyncMock(return_value=None)
        redis.return_value.execute_with_retry = AsyncMock(return_value="1-0")
        reply = await client.post(
            "/api/v1/swarms/dispatch",
            json={"description": "fixture", "graph_type": graph, "parent_task_id": str(parent.id)},
            headers={**auth_headers, "Idempotency-Key": key},
        )
    assert reply.status_code == 201
    job = reply.json()
    assert job["creator_id"] == "service:worker"
    assert job["payload"]["_selva_envelope"]["idempotency_key"] == key
    url = "/api/v1/swarms/tasks/" + job["id"]
    for body in ({"status": "running"}, {"status": "completed", "result": {"ok": True}}):
        assert (await client.patch(url, json=body, headers=auth_headers)).status_code == 409

    async def claim(slot):
        response = await _claim(client, auth_headers, job["id"], graph, idempotency_key=slot)
        return response.status_code

    assert await claim(key[:-1] + "1") == 409
    assert await claim(key) == 200
    assert await claim(key) == 409
    stopped = {"status": "failed", "result": {"error": "fixture"}}
    assert (await client.patch(url, json=stopped, headers=auth_headers)).status_code == 200
    assert await claim(key) == 409
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "failed"
    for table in (ComputeTokenLedger, SwarmTaskOutbox):
        assert len((await db_session.scalars(select(table))).all()) == 1


@pytest.mark.parametrize("case", ["legacy", "stopped", "cross_tenant"])
async def test_unconfirmed_child_remains_readable_and_unstarted(
    client, db_session, auth_headers, monkeypatch, case
):
    _worker(monkeypatch)
    parent = await _task(db_session, org="other" if case == "cross_tenant" else "dev-org")
    parent.status = "cancelled" if case == "stopped" else "running"
    parent.started_at = datetime.now(UTC)
    key = f"selva-child:{parent.id}:0"
    child = await _task(db_session, graph="research")
    child.parent_task_id = parent.id
    child.created_at = datetime.now(UTC) - timedelta(hours=2)
    child.creator_id = None if case == "legacy" else "service:worker"
    child.payload = {"_selva_envelope": {"idempotency_key": key}}
    await db_session.commit()
    response = await _claim(client, auth_headers, child.id, "research", idempotency_key=key)
    assert response.status_code == 409
    reap = await client.post("/api/v1/swarms/tasks/reap-stale", headers=auth_headers)
    assert reap.status_code == 200 and reap.json()["reaped"] == 0
    reply = await client.get(f"/api/v1/swarms/tasks/{child.id}", headers=auth_headers)
    assert reply.status_code == 200
    assert reply.json()["status"] == "queued"
    await db_session.refresh(child)
    assert child.started_at is None and child.completed_at is None


@pytest.mark.parametrize("graph", ["research", "coding", "custom", "project", "puppeteer"])
@pytest.mark.parametrize("old", ["failed", "completed", "cancelled", "interrupted"])
async def test_runtime_writes_cannot_reopen_or_replace_a_finished_task(
    client, db_session, auth_headers, monkeypatch, graph, old
):
    _worker(monkeypatch)
    dates = {} if old == "cancelled" else {"completed_at": datetime.now(UTC)}
    task = await _task(db_session, graph=graph, status=old, dates=dates)
    for next_status in ("running", "failed", "completed", "cancelled"):
        response = await client.patch(
            f"/api/v1/swarms/tasks/{task.id}",
            json={"status": next_status, "result": {"late": True}},
            headers=auth_headers,
        )
        assert response.status_code == 409
    await db_session.refresh(task)
    assert task.status == old and task.payload == {"kept": True}
    assert not list(await db_session.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id)))


@pytest.mark.parametrize("graph", ["coding", "research"])
async def test_duplicate_delivery_cannot_start_work_twice(
    client, db_session, auth_headers, monkeypatch, graph
):
    _worker(monkeypatch)
    task = await _task(db_session, graph=graph)
    url = f"/api/v1/swarms/tasks/{task.id}"
    for code in (200, 409):
        reply = await client.patch(url, json={"status": "running"}, headers=auth_headers)
        assert reply.status_code == code


@pytest.mark.parametrize("graph", ["project", "puppeteer"])
async def test_no_parent_completion_before_claim_or_without_evidence(
    client, db_session, auth_headers, monkeypatch, graph
):
    _worker(monkeypatch)
    task = await _task(db_session, graph=graph)
    url = f"/api/v1/swarms/tasks/{task.id}"
    body = {"status": "completed", "result": {}}
    assert (await client.patch(url, json=body, headers=auth_headers)).status_code == 409
    assert (await _claim(client, auth_headers, task.id, graph)).status_code == 200
    assert (await client.patch(url, json=body, headers=auth_headers)).status_code == 409
    await db_session.refresh(task)
    assert task.status == "running" and task.completed_at is None


@pytest.mark.parametrize("graph", ["project", "puppeteer"])
@pytest.mark.parametrize(
    "case",
    [
        "verified",
        "missing",
        "incomplete",
        "simulated",
        "failed",
        "duplicate",
        "wrong_org",
        "wrong_slot",
        "wrong_creator",
        "count",
        "extra",
        "shortcut",
    ],
)
async def test_parent_matches_every_committed_child(
    client, db_session, auth_headers, monkeypatch, graph, case
):
    _worker(monkeypatch)
    now = datetime.now(UTC)
    task = await _task(db_session, graph=graph, status="running", dates={"started_at": now})
    task_id = task.id
    for index in range(2 if case == "extra" else 1):
        slot = 1 if case == "wrong_slot" else index
        row = SwarmTask(
            description="fixture",
            graph_type="research",
            org_id="other" if case == "wrong_org" else "dev-org",
            parent_task_id=task_id,
            creator_id="person" if case == "wrong_creator" else "service:worker",
            payload={
                "_selva_envelope": {"idempotency_key": f"selva-child:{task_id}:{slot}"},
                "result": {
                    "research_evidence": {"search": "web", "synthesis": "llm", "report": "llm"},
                    "executive_summary": "Fixture",
                    "detailed_findings": "Fixture",
                    "sources": [{"url": "https://example.invalid/item", "title": "Fixture"}],
                    "source_count": 1,
                    "simulated": case == "simulated",
                },
            },
            status="failed" if case == "failed" else "completed",
            started_at=now,
            completed_at=None if case == "incomplete" else now,
        )
        db_session.add(row)
        await db_session.flush()
        if index == 0:
            job = str(row.id)
    await db_session.commit()
    ids = [str(task_id) if case == "missing" else job]
    if case == "duplicate":
        ids.append(job)
    result = {
        "child_task_ids": ids,
        "summary": "Fixture",
        "completed_count": True if case == "count" else len(ids),
    }
    if case == "shortcut":
        result = {"summary": "Fixture", "subtask_count": 1, "success_count": 1}
    reply = await client.patch(
        f"/api/v1/swarms/tasks/{task_id}",
        json={"status": "completed", "result": result},
        headers=auth_headers,
    )
    assert reply.status_code == (200 if case == "verified" else 409)
    await db_session.refresh(task)
    assert task.status == ("completed" if case == "verified" else "running")


async def test_local_puppeteer_retains_its_measured_result_without_child_dispatch(
    client, db_session, auth_headers, monkeypatch
):
    _worker(monkeypatch)
    task = await _task(
        db_session, graph="puppeteer", status="running", dates={"started_at": datetime.now(UTC)}
    )
    url = f"/api/v1/swarms/tasks/{task.id}"
    for success, code in [(False, 409), (0, 409), (2, 409), (1, 200)]:
        result = {"summary": "Fixture", "subtask_count": 1, "success_count": success}
        reply = await client.patch(
            url, json={"status": "completed", "result": result}, headers=auth_headers
        )
        assert reply.status_code == code
