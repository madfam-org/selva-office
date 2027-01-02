"""Refused stream entries get a minimal receipt before ACK, including on reclaim."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from selva_redis_pool import task_stream
from selva_workers import __main__ as worker


class Stream:
    def __init__(self):
        self.message_id = "101-1"
        self.calls = []
        self.receipt = "102-1"
        self.fields = {}
        self.records = []
        self.fail = None

    async def client(self):
        return self

    async def xautoclaim(self, *args, **kwargs):
        return "0-0", [(self.message_id, self.fields)]

    async def xreadgroup(self, **kwargs):
        return [(task_stream.STREAM_KEY, [(self.message_id, self.fields)])]

    async def xpending_range(self, *args):
        pytest.fail("No ordinary retry or full-payload dead letter for a refused kind")

    async def execute_with_retry(self, command, stream, *args):
        self.calls.append(command)
        if command == self.fail:
            raise ConnectionError("test-only outage")
        if command == "xadd":
            assert stream == task_stream.DLQ_KEY
            [fields] = args
            assert list(fields) == ["data"]
            self.records.append(json.loads(fields["data"]))
            return self.receipt
        assert command == "xack" and stream == task_stream.STREAM_KEY
        assert args[-1] == self.message_id
        return 1


@pytest.fixture
def stream(monkeypatch):
    stub = Stream()
    monkeypatch.setattr(task_stream, "get_redis_pool", lambda: stub)
    monkeypatch.setattr(worker, "get_redis_pool", lambda: stub)
    monkeypatch.setattr(worker, "_task_semaphore", asyncio.Semaphore(1))

    def forbidden(*args, **kwargs):
        pytest.fail("A refused task must not build, change status, or run work")

    for name in (
        "_fetch_agent_skills",
        "_update_task_status",
        "_emit_event",
        "_publish_agent_status",
        "run_graph_with_interrupts",
        "_run_custom_with_streaming",
    ):
        monkeypatch.setattr(worker, name, forbidden)
    for kind in worker.GRAPH_BUILDERS:
        monkeypatch.setitem(worker.GRAPH_BUILDERS, kind, forbidden)
    return stub


async def deliver(stream, reclaimed, data):
    stream.fields = {"data": json.dumps(data)}
    consumer = task_stream.TaskStreamConsumer(consumer_name="test")
    if reclaimed:
        await worker._recover_stalled(consumer)
    else:
        [message] = await consumer.read()
        await worker._process_with_semaphore(consumer, *message)


@pytest.mark.parametrize("reclaimed", [False, True])
@pytest.mark.parametrize(
    "partial",
    [
        {},
        {"graph_type": None},
        {"graph_type": []},
        {"graph_type": "sequential"},
        {"graph_type": "parallel"},
        {"graph_type": " coding"},
        {"graph_type": "coding", "task_id": ""},
        {"graph_type": "billing", "task_id": None},
        {"graph_type": "research", "payload": None},
        {"graph_type": "research", "payload": []},
        {"graph_type": "research", "payload": "text"},
        {"graph_type": "support"},
        {"graph_type": "unlisted"},
        {"graph_type": "custom"},
        {"graph_type": "custom", "workflow_yaml": " "},
        {"graph_type": "custom", "workflow_yaml": "not a workflow"},
        {"graph_type": "custom", "payload": {"workflow_yaml": "nested-only"}},
    ],
)
async def test_refusal_records_only_the_stream_reference(stream, reclaimed, partial):
    task = {
        "task_id": "sample-task",
        "org_id": "fictional",
        "description": "private test marker",
        "payload": {"value": "private test marker"},
        **partial,
    }
    await deliver(stream, reclaimed, task)
    assert stream.calls == ["xadd", "xack"]
    assert stream.records == [{"original_id": "101-1", "error": "Unroutable task envelope"}]


@pytest.mark.parametrize("reclaimed", [False, True])
@pytest.mark.parametrize("data", [None, [], 5, "text"])
async def test_non_object_is_quarantined(stream, reclaimed, data):
    await deliver(stream, reclaimed, data)
    assert stream.calls == ["xadd", "xack"]


@pytest.mark.parametrize("reclaimed", [False, True])
@pytest.mark.parametrize(
    ("fail", "receipt", "expected"),
    [
        ("xadd", "102-1", ["xadd"]),
        (None, None, ["xadd"]),
        (None, "invalid", ["xadd"]),
        ("xack", "102-1", ["xadd", "xack"]),
    ],
)
async def test_uncertain_quarantine_never_falls_through(stream, reclaimed, fail, receipt, expected):
    stream.fail = fail
    stream.receipt = receipt
    await deliver(stream, reclaimed, {"graph_type": "sequential", "task_id": "example"})
    assert stream.calls == expected


@pytest.mark.parametrize("reclaimed", [False, True])
async def test_unusable_reference_stays_pending(stream, reclaimed):
    stream.message_id = "not an identifier"
    await deliver(stream, reclaimed, {"graph_type": "parallel"})
    assert stream.calls == []


@pytest.mark.parametrize("reclaimed", [False, True])
async def test_routable_delivery_reaches_the_existing_handler_once(stream, reclaimed, monkeypatch):
    process = AsyncMock()
    monkeypatch.setattr(worker, "process_task", process)
    task = {"graph_type": "research", "task_id": "example", "org_id": "fictional"}
    await deliver(stream, reclaimed, task)
    process.assert_awaited_once_with(task)
    assert stream.calls == ["xack"]


@pytest.mark.parametrize("reclaimed", [False, True])
async def test_bad_definition_never_exposes_compiler_detail(stream, reclaimed, monkeypatch):
    parse = Mock(side_effect=ValueError("private test marker"))
    monkeypatch.setattr("selva_workflows.WorkflowSerializer.from_yaml", parse)
    task = {"graph_type": "custom", "task_id": "example", "workflow_yaml": "example"}
    await deliver(stream, reclaimed, task)
    parse.assert_called_once()
    assert stream.records == [{"original_id": "101-1", "error": "Unroutable task envelope"}]
    assert stream.calls == ["xadd", "xack"]


async def test_held_entry_does_not_stop_reclaim(stream, monkeypatch):
    # The first entry cannot be quarantined. The next delivery must still progress.
    stream.fail = "xadd"
    consumer = task_stream.TaskStreamConsumer(consumer_name="test")
    valid = {"task_id": "test", "graph_type": "research"}
    monkeypatch.setattr(
        consumer, "claim_stalled", AsyncMock(return_value=[("101-0", None), ("101-1", valid)])
    )
    original = worker.process_task

    async def intercept(task):
        if task != valid:
            await original(task)

    process = AsyncMock(side_effect=intercept)
    monkeypatch.setattr(worker, "process_task", process)
    await worker._recover_stalled(consumer)
    assert process.await_count == 2
    assert stream.calls == ["xadd", "xack"]
