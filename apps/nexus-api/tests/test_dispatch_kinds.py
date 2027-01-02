"""Contract tests for executable input, cached replies and historical board kinds."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import pytest
from sqlalchemy import select

from nexus_api.auth import require_a2a_caller
from nexus_api.database import tenant_session
from nexus_api.idempotency import get_idempotency_context
from nexus_api.main import app
from nexus_api.models import ComputeTokenLedger, SwarmTask, SwarmTaskOutbox, Workflow
from nexus_api.routers.swarms import KanbanTaskImportItem
from nexus_api.services.task_outbox import enqueue_task
from nexus_api.tenant import TenantContext, get_tenant

DISPATCH = "/api/v1/swarms/dispatch"
A2A = "/api/v1/a2a/tasks/"
FIXED = {
    "accounting",
    "billing",
    "calibration",
    "campaign",
    "coding",
    "crm",
    "deployment",
    "intelligence",
    "meeting",
    "operations",
    "puppeteer",
    "research",
    "sales",
}


def test_execution_docs_require_real_graphs_and_keep_board_defaults():
    spec = app.openapi()
    for path, expected in (
        (DISPATCH, FIXED | {"custom"}),
        (A2A + "send", {"research"}),
        (A2A + "sendSubscribe", {"research"}),
    ):
        content = spec["paths"][path]["post"]["requestBody"]["content"]
        model = content["application/json"]["schema"]["$ref"].split("/")[-1]
        assert model == ("DispatchRequest" if path == DISPATCH else "TaskRequest")
        schema = spec["components"]["schemas"][model]
        assert "graph_type" in schema["required"]
        field = schema["properties"]["graph_type"]
        assert "default" not in field
        assert set(field["enum"]) == expected
    assert "requestBody" not in spec["paths"][A2A + "{task_id}"]["get"]
    assert KanbanTaskImportItem(description="fixture").graph_type == "sequential"
    assert (
        KanbanTaskImportItem(description="fixture", graph_type="parallel").graph_type == "parallel"
    )


@pytest.mark.parametrize("kind", [None, "sequential", "parallel", "project", "support"])
async def test_invalid_kind_precedes_budget_and_outbox(client, auth_headers, db_session, kind):
    body = {"description": "fixture"}
    if kind is not None:
        body["graph_type"] = kind
    with (
        patch("nexus_api.routers.swarms.get_settings") as settings,
        patch("nexus_api.routers.swarms.get_redis_pool") as redis,
    ):
        response = await client.post(DISPATCH, json=body, headers=auth_headers)
    assert response.status_code == 422
    # Error advice must not suggest retired names to a new caller.
    assert "sequential" not in response.text and "parallel" not in response.text
    settings.assert_not_called()
    redis.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.parametrize(
    ("org", "source"),
    [("dev-org", "a2a"), ("a2a-external", "api"), ("a2a-external", "a2a")],
)
async def test_ordinary_dispatch_cannot_emit_bridge_work(
    client, auth_headers, db_session, monkeypatch, org, source
):
    monkeypatch.setitem(app.dependency_overrides, get_tenant, lambda: TenantContext(org_id=org))
    with (
        patch("nexus_api.routers.swarms.get_settings") as settings,
        patch("nexus_api.routers.swarms.get_redis_pool") as redis,
    ):
        response = await client.post(
            DISPATCH,
            json={"description": "fixture", "graph_type": "research", "source": source},
            headers=auth_headers,
        )
    assert response.status_code == 422
    settings.assert_not_called()
    redis.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.parametrize(
    ("kind", "source"),
    [(None, "api"), ("sequential", "api"), ("parallel", "api"), ("research", "a2a")],
)
async def test_replay_returns_prior_result_before_revalidation(
    client, auth_headers, kind, source, monkeypatch
):
    old = {
        "id": "fixture",
        "title": None,
        "description": "fixture",
        "graph_type": kind or "sequential",
        "assigned_agent_ids": [],
        "payload": {},
        "status": "queued",
        "kanban_status": "todo",
        "priority": "medium",
        "labels": [],
        "due_date": None,
        "creator_id": None,
        "parent_task_id": None,
        "depends_on": [],
        "created_at": "2020-01-01T00:00:00",
        "updated_at": None,
        "completed_at": None,
    }
    ctx = SimpleNamespace(is_replay=True, cached=old)
    monkeypatch.setitem(app.dependency_overrides, get_idempotency_context, lambda: ctx)
    body = {"description": "fixture", "source": source}
    if kind is not None:
        body["graph_type"] = kind
    with patch("nexus_api.routers.swarms.get_settings") as settings:
        response = await client.post(DISPATCH, json=body, headers=auth_headers)
    assert response.status_code == 201
    assert response.json() == old
    settings.assert_not_called()


@pytest.mark.parametrize(
    "definition",
    [
        "  ",
        "nodes: []",
        "unlogged-fixture: [",
        "name: demo\nnodes: [{id: a, type: passthrough}]\nentry_node: missing",
        "name: unlogged-fixture\nnodes: [{id: __start__, type: passthrough}]",
        "name: unlogged-fixture\nnodes: [{id: __interrupt__, type: passthrough}]",
        "name: unlogged-fixture\nnodes: [{id: configurable, type: passthrough}]",
    ],
)
async def test_custom_rejects_invalid_saved_definition(
    client, auth_headers, db_session, definition
):
    saved = Workflow(name="fixture", yaml_content=definition, org_id="dev-org")
    db_session.add(saved)
    await db_session.flush()
    with patch("nexus_api.routers.swarms.get_redis_pool") as redis:
        resp = await client.post(
            DISPATCH,
            headers=auth_headers,
            json={"description": "fixture", "graph_type": "custom", "workflow_id": str(saved.id)},
        )
    assert "unlogged-fixture" not in resp.text
    assert resp.status_code == 422
    redis.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.parametrize("method", ["send", "sendSubscribe"])
async def test_a2a_rejects_before_opening_dispatch_session(client, monkeypatch, method):
    # The caller and intake gates have separate coverage in test_a2a_caller_identity.
    monkeypatch.setitem(app.dependency_overrides, require_a2a_caller, lambda: None)
    with (
        patch("nexus_api.database.tenant_session", wraps=tenant_session) as session,
        patch("nexus_api.services.task_outbox.enqueue_task", new_callable=AsyncMock) as enqueue,
    ):
        for kind in (
            None,
            "sequential",
            "parallel",
            "custom",
            "support",
            " coding",
            "Coding",
            "project",
            *sorted(FIXED - {"research"}),
        ):
            body = {"description": "fixture"}
            if kind is not None:
                body["graph_type"] = kind
            response = await client.post(A2A + method, json=body)
            assert response.status_code == 422
            assert "text/event-stream" not in response.headers.get("content-type", "")
    # Audit middleware may independently open a tenant session.
    assert call(org_id="a2a-external") not in session.call_args_list
    enqueue.assert_not_awaited()


async def test_explicit_research_remains_available_in_a2a(client, monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, require_a2a_caller, lambda: None)
    with (
        patch("nexus_api.database.tenant_session", wraps=tenant_session) as session,
        patch("nexus_api.services.task_outbox.get_redis_pool") as redis,
    ):
        publish = AsyncMock(return_value="1-0")
        redis.return_value.execute_with_retry = publish
        response = await client.post(
            A2A + "send", json={"description": "fixture", "graph_type": "research"}
        )
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    session.assert_any_call(org_id="a2a-external")
    publish.assert_awaited_once()
    message = json.loads(publish.await_args.args[2]["data"])
    assert message["org_id"] == "a2a-external"
    assert message["source"] == "a2a"
    assert message["graph_type"] == "research"
    assert message["task_id"] == response.json()["task_id"]


@pytest.mark.parametrize("kind", [None, "sequential", "project", "custom", "support"])
async def test_outbox_requires_a_fixed_graph_before_any_write(kind):
    db = AsyncMock()
    task = SwarmTask(graph_type=kind, description="fixture", org_id="fixture")
    with (
        patch("nexus_api.services.task_outbox.get_redis_pool") as redis,
        pytest.raises(ValueError, match="graph_type"),
    ):
        await enqueue_task(db, task, source="fixture")
    redis.assert_not_called()
    db.add.assert_not_called()
    db.flush.assert_not_awaited()


@pytest.mark.parametrize("kind", ["project", "puppeteer", "coding", "custom"])
async def test_external_parent_cannot_reach_publication(kind):
    db = AsyncMock()
    task = SwarmTask(graph_type=kind, description="fixture", org_id="a2a-external")
    with pytest.raises(ValueError, match="graph_type"):
        await enqueue_task(db, task, source="a2a")
    db.add.assert_not_called()
    db.flush.assert_not_awaited()
