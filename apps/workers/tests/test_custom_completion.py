"""Only an observed, uninterrupted local workflow may earn a worker completion."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from selva_workers import __main__ as worker
from selva_workers import learning
from selva_workflows import WorkflowCompiler, WorkflowSerializer

CHAIN = """
name: values
entry_node: start
nodes:
  - {id: end, type: passthrough}
  - {id: start, type: literal, literal_value: 5}
edges:
  - {source: start, target: end}
"""


@pytest.mark.parametrize("sync_only", [False, True])
async def test_verified_values_reach_worker_receipt(monkeypatch, sync_only):
    saver = MemorySaver()
    if sync_only:
        # The production PostgresSaver shares these unimplemented async methods.
        for name in ("aget_tuple", "aput", "aput_writes"):
            method = getattr(BaseCheckpointSaver, name)
            monkeypatch.setattr(saver, name, method.__get__(saver))
    monkeypatch.setattr(worker, "checkpointer", saver)
    monkeypatch.setattr(WorkflowCompiler, "_load_plugins", lambda self: None)
    monkeypatch.setattr(worker, "_fetch_agent_skills", AsyncMock(return_value=[]))
    status, emit, publish = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(worker, "_update_task_status", status)
    monkeypatch.setattr(worker, "_emit_event", emit)
    monkeypatch.setattr(worker, "_publish_agent_status", publish)
    reflexion = AsyncMock()
    monkeypatch.setattr(learning, "generate_reflexion", reflexion)
    for name in (
        "record_experience",
        "update_agent_performance",
        "update_bandit_reward",
    ):
        monkeypatch.setattr(learning, name, AsyncMock())
    handler = AsyncMock()
    monkeypatch.setattr(worker, "InterruptHandler", Mock(return_value=handler))
    await worker.process_task(
        {"graph_type": "custom", "task_id": "local", "org_id": "unit", "workflow_yaml": CHAIN}
    )
    calls = status.await_args_list
    assert [c.args[2] for c in calls] == ["running", "completed"]
    assert calls[1].args[3] == {"completed_nodes": 2}
    assert all(c.kwargs["org_id"] == "unit" for c in calls)
    assert [c.kwargs["event_type"] for c in emit.await_args_list] == [
        "task.started",
        "task.completed",
    ]
    progress = publish.await_args_list
    assert [
        c.kwargs.get("current_node_id") for c in progress if c.kwargs.get("current_node_id")
    ] == ["start", "end"]
    saved = saver.get_tuple({"configurable": {"thread_id": "local"}})
    assert saved is not None
    assert saved.checkpoint["channel_values"]["__root__"]["workflow_variables"]["start"] == 5
    handler.create_approval_request.assert_not_awaited()
    handler.close.assert_awaited_once()
    reflexion.assert_not_awaited()


@pytest.mark.parametrize(
    "text",
    [
        *[
            CHAIN.replace("passthrough", t)
            for t in ("human", "agent", "python_runner", "batch", "subgraph", "loop_counter")
        ],
        CHAIN.replace("passthrough", "passthrough, tools: [scope]"),
        CHAIN.replace("target: end", "target: end, condition: {keyword: yesword}"),
        CHAIN.replace("target: end", "target: end, carry_data: false"),
        CHAIN.replace("target: end", "target: end, transform: test"),
        CHAIN.replace("target: end", "target: start"),
        CHAIN.replace("entry_node: start", "entry_node: end"),
        CHAIN.replace("edges:", "  - {id: more, type: passthrough}\nedges:")
        + "  - {source: start, target: more}\n",
    ],
    ids=[
        "human",
        "agent",
        "runner",
        "batch",
        "subgraph",
        "counter",
        "tools",
        "condition",
        "drop",
        "transform",
        "cycle",
        "orphan",
        "fork",
    ],
)
def test_never_deduce_completion_from_other_nodes_or_routes(text):
    assert not worker._plain_steps(WorkflowSerializer.from_yaml(text))


def plain():
    steps = worker._plain_steps(WorkflowSerializer.from_yaml(CHAIN))
    initial = {
        "task_id": "local",
        "agent_id": "unit",
        "status": "running",
        "requires_approval": False,
        "approval_request_id": None,
        "result": None,
        "workflow_variables": {},
    }
    first = dict(initial, current_node_id="start", workflow_variables={"start": 5})
    end = dict(first, current_node_id="end")
    return steps, initial, first, end


@pytest.mark.parametrize(
    "fault",
    [
        "short",
        "empty",
        "extra",
        "order",
        "missing",
        "error",
        "blocked",
        "premature",
        "approval",
        "value",
        "state",
        "thread",
        "pending",
        "interrupts",
        "tasks",
    ],
)
async def test_partial_or_inconsistent_execution_fails(monkeypatch, fault):
    steps, initial, first, end = plain()
    last = dict(end)
    events = [{"start": first}, {"end": last}]
    snapshot = SimpleNamespace(
        next=(),
        tasks=(),
        interrupts=(),
        values=end,
        config={"configurable": {"thread_id": "local"}},
    )
    if fault == "short":
        events.pop()
    elif fault == "empty":
        events.clear()
    elif fault == "extra":
        events.append(None)
    elif fault == "order":
        events.reverse()
    elif fault == "missing":
        first.pop("status")
    elif fault in ("error", "blocked", "premature"):
        first["status"] = "completed" if fault == "premature" else fault
    elif fault == "approval":
        last["requires_approval"] = True
    elif fault == "value":
        last["workflow_variables"] = {}
    elif fault == "thread":
        snapshot.config["configurable"]["thread_id"] = "other"
    elif fault == "state":
        snapshot.values = dict(end, task_id="other")
    else:
        setattr(snapshot, "next" if fault == "pending" else fault, ("wait",))
    compiled = Mock()
    compiled.stream.return_value = (event for event in events)
    compiled.get_state.return_value = snapshot
    monkeypatch.setattr(worker, "_publish_agent_status", AsyncMock())
    result = await worker._run_plain_steps(compiled, initial, "local", "unit", steps)
    assert result == {"status": "error", "result": {"error": "execution_unconfirmed"}}


async def test_cancelled_progress_stops_before_next_node(monkeypatch):
    steps, initial, first, end = plain()
    publishing, closed = asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    consumed = []

    def stream(*args, **kwargs):
        try:
            consumed.append("start")
            yield {"start": first}
            consumed.append("end")
            yield {"end": end}
        finally:
            loop.call_soon_threadsafe(closed.set)

    async def publish(*args, **kwargs):
        publishing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, "_publish_agent_status", publish)
    task = asyncio.create_task(
        worker._run_plain_steps(Mock(stream=stream), initial, "local", "unit", steps)
    )
    try:
        await asyncio.wait_for(publishing.wait(), 3)
    finally:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(closed.wait(), 3)
    assert consumed == ["start"]
