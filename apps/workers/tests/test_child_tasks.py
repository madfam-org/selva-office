"""The child API is the authority. No actual work, credentials or HTTP."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest

from selva_workers import __main__ as worker
from selva_workers import child_tasks as child

PARENT, JOB = str(uuid4()), str(uuid4())
PLAN = {"graph_type": "research", "description": "Check the dimensions"}
PROOF = {
    "research_evidence": {"search": "web", "synthesis": "llm", "report": "llm"},
    "executive_summary": "Summary",
    "detailed_findings": "Findings",
    "sources": [{"url": "https://example.invalid/item", "title": "Item"}],
    "source_count": 1,
}
CODE = {
    "coding": {
        "test_source": "pytest",
        "test_exit": 0,
        "tests_passed": True,
        "approved": True,
        "commit_exit": 0,
        "push_exit": 0,
        "pushed": True,
    }
}


def parent(status="running", **other):
    return dict(id=PARENT, graph_type="project", status=status, completed_at=None) | other


def task(status="completed", *, slot=0, **other):
    result = other.pop("payload", {"result": PROOF} if status == "completed" else {})
    return (
        dict(
            id=JOB,
            graph_type="research",
            description=PLAN["description"],
            status=status,
            parent_task_id=PARENT,
            completed_at="2025-01-01T00:00:00+00:00" if status == "completed" else None,
            creator_id="service:worker",
            payload={
                "_selva_envelope": {"idempotency_key": f"selva-child:{PARENT}:{slot}"},
                **result,
            },
        )
        | other
    )


def context(**other):
    return (
        dict(
            task_id=PARENT,
            org_id="org-test",
            children_claimed=True,
            child_deadline=time.monotonic() + 20,
        )
        | other
    )


@pytest.fixture
def api(monkeypatch):
    from selva_workers import config

    monkeypatch.setenv("NEXUS_API_URL", "https://nexus.invalid")
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(worker_api_token="unit"))
    monkeypatch.setattr(child, "POLL_DELAY", 0)
    monkeypatch.setattr(child, "MAX_POLLS", 3)
    calls, replies = [], []

    def respond(request):
        assert request.headers["X-Selva-Tenant-Org"] == "org-test"
        assert request.headers["Authorization"] == "Bearer unit"
        assert str(request.url).startswith("https://nexus.invalid/api/v1/swarms/")
        calls.append(request)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, text="private details")
        return httpx.Response(201 if request.method == "POST" else 200, json=reply)

    make_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: make_client(transport=httpx.MockTransport(respond), **kw)
    )
    return calls, replies


def methods(calls):
    return [c.method for c in calls]


@pytest.mark.asyncio
async def test_only_retry_not_yet_visible_before_start(api):
    calls, replies = api
    replies.extend([404, parent("queued"), parent()])
    assert await child.claim_parent(PARENT, "org-test", "project")
    assert methods(calls) == ["GET", "GET", "PATCH"]
    assert all(c.url.path.endswith("/tasks/" + PARENT) for c in calls)
    assert json.loads(calls[-1].content) == {"graph_type": "project", "action": "start_once"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        409,
        422,
        500,
        httpx.ReadTimeout("private"),
        parent("failed"),
        parent(id=str(uuid4())),
        parent(graph_type="puppeteer"),
        parent(completed_at="yesterday"),
        [],
        {},
    ],
)
async def test_ambiguous_claim_never_repeated(api, reply):
    calls, replies = api
    replies.extend([parent("queued"), reply])
    assert not await child.claim_parent(PARENT, "org-test", "project")
    assert methods(calls) == ["GET", "PATCH"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [404, 401, parent(), parent("queued", id=JOB), parent("failed")])
async def test_no_start_after_reclaim_or_rejection(api, reply):
    calls, replies = api
    replies.extend([reply] * 3)
    assert not await child.claim_parent(PARENT, "org-test", "project")
    assert methods(calls) == ["GET"] * (3 if reply == 404 else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "org", ["", "platform", "a2a-external", None, 42, " space", " ", "default"]
)
async def test_matching_tenant_required(api, org):
    assert not await child.claim_parent(PARENT, org, "project")
    assert api[0] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("key,val", [("url", ""), ("token", "dev-bypass"), ("token", "")])
async def test_no_unconfigured_calls(api, monkeypatch, key, val):
    from selva_workers import config

    if key == "url":
        monkeypatch.delenv("NEXUS_API_URL")
    else:
        monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(worker_api_token=val))
    assert not await child.claim_parent(PARENT, "org-test", "project")
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(), "project", PLAN, 0)
    assert api[0] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("graph", ["research", "coding"])
async def test_get_verified_child_after_exactly_one_post(api, graph):
    calls, replies = api
    proof = PROOF if graph == "research" else CODE
    replies.extend(
        [
            parent(),
            task("queued", graph_type=graph, slot=2),
            task("pending", graph_type=graph, slot=2),
            task("running", graph_type=graph, slot=2),
            task(graph_type=graph, slot=2, payload={"result": proof}),
        ]
    )
    plan = PLAN | {"graph_type": graph, "required_skills": ["docs"], "title": "Review"}
    got = await child.run_child(context(), "project", plan, 2)
    assert got == {"task_id": JOB, "index": 2, "success": True, "result": proof}
    assert methods(calls) == ["GET", "POST", "GET", "GET", "GET"]
    assert calls[0].url.path.endswith("/tasks/" + PARENT)
    assert all(c.url.path.endswith("/tasks/" + JOB) for c in calls[2:])
    post = calls[1]
    assert post.url.path.endswith("/swarms/dispatch")
    assert post.headers["Idempotency-Key"] == f"selva-child:{PARENT}:2"
    assert json.loads(post.content) == {
        "graph_type": graph,
        "description": plan["description"],
        "required_skills": ["docs"],
        "parent_task_id": PARENT,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        {"task": {"id": JOB}},
        402,
        403,
        422,
        429,
        503,
        httpx.ReadTimeout("private"),
        task("simulated"),
        task("failed"),
        task(id=PARENT),
        task("queued", parent_task_id=""),
        task("queued", slot=1),
        task("queued", creator_id=None),
        task(graph_type="coding"),
        task(description="Other task"),
    ],
)
async def test_no_retry_after_uncertain_or_refused_submission(api, reply):
    calls, replies = api
    replies.extend([parent(), reply])
    with pytest.raises(child.ChildUnconfirmedError) as failure:
        await child.run_child(context(), "project", PLAN, 0)
    assert methods(calls) == ["GET", "POST"]
    assert "private" not in str(failure.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        404,
        503,
        httpx.ReadTimeout("private"),
        {},
        task("cancelled"),
        task("failed"),
        task("simulated"),
        task(id=str(uuid4())),
        task(parent_task_id=JOB),
        task(slot=1),
        task(creator_id=None),
        task(graph_type="coding"),
        task(completed_at=""),
        task(completed_at=None),
        task(completed_at="2025-01-01"),
        task(completed_at="tomorrow"),
        task(payload={}),
        task(payload={"result": {"status": "simulated"}}),
        task(payload={"result": PROOF | {"sources": []}}),
        task(payload={"result": PROOF | {"source_count": True}}),
        task(payload={"result": PROOF | {"research_evidence": None}}),
        task(payload={"result": PROOF | {"error": "failure"}}),
    ],
)
async def test_completed_post_is_never_proof(api, reply):
    calls, replies = api
    replies.extend([parent(), task(), reply])
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(), "project", PLAN, 0)
    assert methods(calls) == ["GET", "POST", "GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"approved": False},
        {"test_source": "simulated"},
        {"test_exit": False},
        {"push_exit": 1},
        {"commit_exit": None},
        {"pushed": False},
        {"tests_passed": False},
    ],
)
async def test_coding_requires_approved_observed_success(api, fields):
    calls, replies = api
    claim = {"coding": CODE["coding"] | fields}
    replies.extend(
        [
            parent(),
            task("queued", graph_type="coding"),
            task(graph_type="coding", payload={"result": claim}),
        ]
    )
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(), "project", PLAN | {"graph_type": "coding"}, 0)
    assert methods(calls) == ["GET", "POST", "GET"]


@pytest.mark.asyncio
async def test_poll_reads_bounded(api):
    calls, replies = api
    replies.extend([parent(), task("queued"), *[task("running")] * 4])
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(), "project", PLAN, 0)
    assert methods(calls) == ["GET", "POST", "GET", "GET", "GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [parent("cancelled"), parent(id=JOB), parent(graph_type="coding"), 503]
)
async def test_recheck_parent_before_dispatch(api, reply):
    calls, replies = api
    replies.append(reply)
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(), "project", PLAN, 0)
    assert methods(calls) == ["GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"child_deadline": 0},
        {"children_claimed": False},
        {"org_id": ""},
        {"task_id": "local-sim"},
    ],
)
async def test_no_work_without_live_claim(api, fields):
    with pytest.raises(child.ChildUnconfirmedError):
        await child.run_child(context(**fields), "project", PLAN, 0)
    assert not api[0]


@pytest.mark.parametrize(
    "last",
    [
        {},
        None,
        "x",
        {"description": "example"},
        PLAN | {"description": "  "},
        PLAN | {"description": "x" * 2001},
        PLAN | {"required_skills": "wrong"},
        PLAN | {"required_skills": [""]},
        PLAN | {"required_skills": [{}]},
        PLAN | {"graph_type": None},
        PLAN | {"graph_type": "puppeteer"},
        PLAN | {"graph_type": "crm"},
        PLAN | {"graph_type": "review"},
        PLAN | {"graph_type": "project"},
        PLAN | {"graph_type": "fast_coding"},
        PLAN | {"graph_type": "deployment"},
        PLAN | {"graph_type": "custom"},
    ],
)
def test_validate_entire_plan(last):
    assert not child.valid_plan([PLAN, last], 7)
    assert not child.valid_plan([], 7)
    assert not child.valid_plan([PLAN] * 8, 7)
    assert child.valid_plan([PLAN], 7)


@pytest.fixture
def flow(api, monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from selva_workers import config, event_emitter, inference, prompts
    from selva_workers.graphs.project import build_project_graph
    from selva_workers.graphs.puppeteer import build_puppeteer_graph

    settings = config.get_settings()
    settings.event_emit_timeout_seconds = 1
    settings.nexus_api_url = "https://nexus.invalid"
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(event_emitter, "emit_event", AsyncMock())
    monkeypatch.setattr(inference, "get_model_router", lambda: object())
    monkeypatch.setattr(prompts, "build_experience_context", AsyncMock(return_value=""))
    import selva_orchestrator

    orchestrator = MagicMock()
    orchestrator.select_agents.return_value = ["agent"]
    monkeypatch.setattr(selva_orchestrator, "PuppeteerOrchestrator", lambda: orchestrator)
    monkeypatch.setenv("PUPPETEER_DISPATCH_SUBTASKS", "true")

    def run(kind, model, **overrides):
        mock = AsyncMock(side_effect=model)
        monkeypatch.setattr(inference, "call_llm", mock)
        graph = build_project_graph() if kind == "project" else build_puppeteer_graph()
        state = context(status="running", description="Plan work", messages=[], agent_id="agent")
        state.update(overrides)
        return graph.compile().invoke(state), mock

    return run


ANALYSIS = json.dumps({"constraints": [], "resources": [], "risks": [], "metrics": ["Coverage"]})


@pytest.mark.parametrize("kind", ["project", "puppeteer"])
@pytest.mark.parametrize(
    "malformed",
    [
        "no plan",
        "[]",
        "null",
        json.dumps([PLAN, {"description": "Missing type"}]),
        json.dumps([PLAN, PLAN | {"graph_type": "deployment"}]),
        json.dumps([PLAN] * 8),
        RuntimeError("private"),
    ],
)
def test_bad_plan_runs_no_children(api, flow, kind, malformed):
    result, _ = flow(kind, ([ANALYSIS] if kind == "project" else []) + [malformed])
    assert result["status"] == "error"
    assert not api[0]
    assert "private" not in str(result)


@pytest.mark.parametrize("analysis", ["", "null", "{}", RuntimeError("private")])
def test_analysis_failure_stops_before_planning(api, flow, analysis):
    result, model = flow("project", [analysis, json.dumps([PLAN])])
    assert result["status"] == "error"
    assert model.await_count == 1
    assert not api[0]
    assert "private" not in str(result)


@pytest.mark.parametrize("kind", ["project", "puppeteer"])
@pytest.mark.parametrize(
    "reply", [task("failed"), task("cancelled"), task("simulated"), task("running")]
)
def test_parent_stops_before_next_slot(api, flow, kind, reply):
    calls, replies = api
    replies.extend([parent(graph_type=kind), task("queued"), reply, reply, reply])
    result, model = flow(
        kind, ([ANALYSIS] if kind == "project" else []) + [json.dumps([PLAN, PLAN])], max_parallel=1
    )
    assert result["status"] == "error"
    assert methods(calls).count("POST") == 1
    assert model.await_count == (2 if kind == "project" else 1)


@pytest.mark.parametrize("kind", ["project", "puppeteer"])
@pytest.mark.parametrize("duplicate", [False, True])
def test_compiled_parent_requires_distinct_receipts(api, flow, kind, duplicate):
    calls, replies = api
    second = JOB if duplicate else str(uuid4())
    for slot, job in enumerate((JOB, second)):
        replies.extend(
            [parent(graph_type=kind), task("queued", slot=slot, id=job), task(slot=slot, id=job)]
        )
    model = ([ANALYSIS] if kind == "project" else []) + [json.dumps([PLAN, PLAN]), "Collected"]
    result, _ = flow(kind, model, max_parallel=1)
    assert result["status"] == ("error" if duplicate else "completed")
    if not duplicate:
        assert result["result"]["child_task_ids"] == [JOB, second]
        assert result["result"]["completed_count"] == 2
    assert methods(calls) == ["GET", "POST", "GET"] * 2
    assert calls[1].headers["idempotency-key"] != calls[4].headers["idempotency-key"]


@pytest.mark.parametrize("kind", ["project", "puppeteer"])
def test_unclaimed_plan_never_dispatches(api, flow, kind):
    result, _ = flow(kind, [ANALYSIS, json.dumps([PLAN])], children_claimed=False)
    assert result["status"] == "error"
    assert not api[0]


def test_exhausted_project_does_not_complete(api, flow):
    calls, replies = api
    replies.extend([parent(), task("queued"), task()])
    result, _ = flow("project", [ANALYSIS, json.dumps([PLAN, PLAN])], max_iterations=1)
    assert result["status"] == "error"
    assert methods(calls) == ["GET", "POST", "GET"]


@pytest.mark.parametrize("answer", [RuntimeError("private"), "", "   ", None])
def test_local_inference_failure_never_succeeds(api, flow, monkeypatch, answer):
    monkeypatch.delenv("PUPPETEER_DISPATCH_SUBTASKS")
    result, _ = flow(
        "puppeteer",
        [json.dumps([{"description": "Question", "type": "general"}]), answer],
        children_claimed=False,
    )
    assert result["status"] == "error"
    assert "private" not in str(result)
    assert not api[0]


def test_local_puppeteer_has_no_external_dispatch(api, flow, monkeypatch):
    monkeypatch.delenv("PUPPETEER_DISPATCH_SUBTASKS")
    result, _ = flow(
        "puppeteer",
        [json.dumps([{"description": "Question", "type": "general"}]), "Observation", "Summary"],
        children_claimed=False,
    )
    assert result["status"] == "completed"
    assert result["result"]["summary"] == "Summary"
    assert not api[0]


def delivery():
    key = f"selva-child:{PARENT}:0"
    return {
        **PLAN,
        "task_id": JOB,
        "org_id": "org-test",
        "source": "api",
        "idempotency_key": key,
        "payload": {"_selva_envelope": {"idempotency_key": key}},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rows",
    [
        [task("queued", creator_id=None)],
        [task("queued", slot=1)],
        [task("running")],
        [task("queued"), 409],
        [task("queued"), httpx.ReadTimeout("unknown")],
        [task("queued"), task("running", id=PARENT)],
    ],
)
async def test_no_execution_without_committed_child_start(api, rows, monkeypatch):
    graph = Mock(side_effect=AssertionError("No work before an admitted start"))
    monkeypatch.setitem(worker.GRAPH_BUILDERS, "research", graph)
    calls, replies = api
    replies.extend(rows)
    with pytest.raises(child.ChildUnconfirmedError):
        await worker.process_task(delivery())
    graph.assert_not_called()
    assert methods(calls) == ["GET", "PATCH"][: len(rows)]


def worker_stubs(monkeypatch):
    graph = AsyncMock(return_value={"status": "completed", "result": PROOF})
    monkeypatch.setitem(worker.GRAPH_BUILDERS, "research", Mock())
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: SimpleNamespace(
            nexus_api_url="https://nexus.invalid", redis_url="mock", approval_timeout=1
        ),
    )
    monkeypatch.setattr(worker, "run_graph_with_interrupts", graph)
    monkeypatch.setattr(worker, "_fetch_agent_skills", AsyncMock(return_value=[]))
    monkeypatch.setattr(worker, "_publish_agent_status", AsyncMock())
    monkeypatch.setattr(worker, "_emit_event", AsyncMock())
    monkeypatch.setattr(worker, "InterruptHandler", Mock(return_value=AsyncMock()))
    monkeypatch.setattr(worker, "_update_task_status", Mock(side_effect=AssertionError))
    monkeypatch.setattr("selva_workers.learning.record_experience", AsyncMock())
    monkeypatch.setattr("selva_workers.learning.update_agent_performance", AsyncMock())
    monkeypatch.setattr("selva_workers.learning.update_bandit_reward", AsyncMock())
    pool = SimpleNamespace(execute_with_retry=AsyncMock(return_value=None))
    monkeypatch.setattr(worker, "get_redis_pool", lambda: pool)
    return graph, pool


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("write", "read", "verified"),
    [
        (task(), task(), True),
        (httpx.ReadTimeout("lost"), task(), True),
        (task(), httpx.ReadTimeout("lost"), False),
        (503, task("running"), False),
        (task(), task(slot=1), False),
        (task(), task(creator_id=None), False),
        (task(), task(payload={"result": PROOF | {"executive_summary": "different"}}), False),
    ],
)
async def test_only_confirmed_outcome_can_ack(api, monkeypatch, write, read, verified):
    calls, replies = api
    replies.extend([task("queued"), task("running"), write, read])
    graph, pool = worker_stubs(monkeypatch)
    consumer = AsyncMock()
    await worker._deliver(consumer, "2-1", delivery())
    assert methods(calls) == ["GET", "PATCH", "PATCH", "GET"]
    assert json.loads(calls[1].content)["idempotency_key"] == delivery()["idempotency_key"]
    assert json.loads(calls[2].content) == {"status": "completed", "result": PROOF}
    graph.assert_awaited_once()
    assert consumer.ack.await_count == int(verified)
    assert pool.execute_with_retry.await_count == int(not verified)
    assert len(worker._emit_event.await_args_list) == 1 + int(verified)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "record",
    [
        task("queued"),
        task(),
        task(
            "failed",
            completed_at="2025-01-01T00:00:00+00:00",
            payload={"result": {"error": "fixture"}},
        ),
        503,
    ],
)
async def test_recovery_reads_only_and_never_runs_again(api, monkeypatch, record):
    calls, replies = api
    replies.append(record)
    graph = Mock(side_effect=AssertionError("Never replay a recovered child"))
    monkeypatch.setitem(worker.GRAPH_BUILDERS, "research", graph)
    pool = SimpleNamespace(execute_with_retry=AsyncMock(return_value="3-1"))
    monkeypatch.setattr(worker, "get_redis_pool", lambda: pool)
    consumer = AsyncMock()
    consumer.claim_stalled.return_value = [("2-1", delivery())]
    await worker._recover_stalled(consumer)
    assert methods(calls) == ["GET"]
    graph.assert_not_called()
    consumer.ack.assert_awaited_once_with("2-1")
    if isinstance(record, dict) and record["status"] in ("completed", "failed"):
        pool.execute_with_retry.assert_not_called()
    else:
        receipt = json.loads(pool.execute_with_retry.await_args.args[2]["data"])
        assert receipt == {"original_id": "2-1", "error": "Task status unconfirmed"}


@pytest.mark.asyncio
async def test_parallel_recovery_does_not_run_or_ack_an_active_child(api, monkeypatch):
    calls, replies = api
    replies.extend([task("queued"), task("running"), task("running"), task(), task()])
    graph, pool = worker_stubs(monkeypatch)
    entered, release = asyncio.Event(), asyncio.Event()

    async def pause(*args):
        entered.set()
        await release.wait()
        return {"status": "completed", "result": PROOF}

    graph.side_effect = pause
    active, recovering = AsyncMock(), AsyncMock()
    recovering.claim_stalled.return_value = [("2-1", delivery())]
    original = asyncio.create_task(worker._deliver(active, "2-1", delivery()))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        await asyncio.wait_for(worker._recover_stalled(recovering), timeout=1)
        recovering.ack.assert_not_awaited()
        active.ack.assert_not_awaited()
    finally:
        release.set()
        await original
    assert methods(calls) == ["GET", "PATCH", "GET", "PATCH", "GET"]
    graph.assert_awaited_once()
    pool.execute_with_retry.assert_not_called()
    active.ack.assert_awaited_once_with("2-1")


@pytest.mark.asyncio
async def test_pending_visibility_retries_only_reads_before_one_start(api, monkeypatch):
    calls, replies = api
    replies.extend(
        [task("pending"), task("pending"), task("queued"), task("running"), task(), task()]
    )
    graph, pool = worker_stubs(monkeypatch)
    consumer = AsyncMock()
    await worker._deliver(consumer, "2-1", delivery())
    assert methods(calls) == ["GET", "GET", "GET", "PATCH", "PATCH", "GET"]
    assert all(c.url.path.endswith("/tasks/" + JOB) for c in calls)
    assert json.loads(calls[3].content)["action"] == "start_once"
    assert json.loads(calls[4].content)["status"] == "completed"
    graph.assert_awaited_once()
    pool.execute_with_retry.assert_not_called()
    consumer.ack.assert_awaited_once_with("2-1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("recovered", "rows"),
    [
        (False, [task("pending")] * 3),
        (False, [task("pending"), httpx.ReadTimeout("waiting")]),
        (True, [task("pending")]),
    ],
)
async def test_uncommitted_publication_keeps_delivery_pending(api, monkeypatch, recovered, rows):
    calls, replies = api
    replies.extend(rows)
    graph, pool = worker_stubs(monkeypatch)
    pool.execute_with_retry.return_value = "3-1"
    consumer = AsyncMock()
    await worker._deliver(consumer, "2-1", delivery(), recovered=recovered)
    assert methods(calls) == ["GET"] * len(rows)
    graph.assert_not_awaited()
    worker._emit_event.assert_not_awaited()
    pool.execute_with_retry.assert_not_called()
    consumer.ack.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([task("pending", slot=1)], ["GET"]),
        ([task("pending"), task("queued", slot=1)], ["GET", "GET"]),
        ([task("pending"), task("cancelled")], ["GET", "GET"]),
        ([task("pending"), task("queued"), httpx.ReadTimeout("lost")], ["GET", "GET", "PATCH"]),
    ],
)
async def test_pending_visibility_preserves_slot_and_one_shot_claim(
    api, monkeypatch, rows, expected
):
    calls, replies = api
    replies.extend(rows)
    graph, _ = worker_stubs(monkeypatch)
    with pytest.raises(child.ChildUnconfirmedError) as exc:
        await worker.process_task(delivery())
    assert not isinstance(exc.value, child.ChildInFlightError)
    assert methods(calls) == expected
    graph.assert_not_awaited()


def test_only_coordinated_messages_use_child_execution():
    assert child.ChildDelivery.parse({"idempotency_key": "ordinary"}) is None
    external = {"source": "a2a", "org_id": "a2a-external", "payload": delivery()["payload"]}
    assert child.ChildDelivery.parse(external) is None
    with pytest.raises(child.ChildUnconfirmedError):
        child.ChildDelivery.parse(delivery() | {"idempotency_key": "ordinary"})


@pytest.mark.parametrize("status", ["failed", "completed"])
@pytest.mark.parametrize(
    "case", ["ok", "cancelled", "running", "other", "no_stamp", "lost", "different", "no_read"]
)
async def test_parent_outcome_requires_matching_committed_read(api, status, case):
    calls, replies = api
    result = {"summary": "Fixture", "completed_count": 1, "child_task_ids": [JOB]}
    row = parent(status, payload={"result": result}, completed_at="2026-01-02T03:04:05+00:00")
    observed = {
        "cancelled": {"status": "cancelled"},
        "running": {"status": "running"},
        "other": {"id": JOB},
        "no_stamp": {"completed_at": None},
        "different": {"payload": {"result": {}}},
    }.get(case, {})
    write = httpx.ReadTimeout("lost") if case == "lost" else (409 if case == "cancelled" else row)
    replies.extend([write, 503 if case == "no_read" else row | observed])
    if case in ("ok", "lost"):
        await child.finish_parent(PARENT, "org-test", "project", status, result)
    else:
        with pytest.raises(child.ChildUnconfirmedError):
            await child.finish_parent(PARENT, "org-test", "project", status, result)
    assert methods(calls) == ["PATCH", "GET"]
    assert json.loads(calls[0].content) == {"status": status, "result": result}
    assert all(c.url.path.endswith("/tasks/" + PARENT) for c in calls)
