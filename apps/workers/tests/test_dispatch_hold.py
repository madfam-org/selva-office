"""Only routable, unstarted outbox work is eligible for another publication attempt."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from selva_redis_pool.task_stream import STREAM_KEY
from selva_workers import __main__ as worker


def row(name, kind="research", **extra):
    return {
        "id": "outbox-" + name,
        "task_id": name,
        "org_id": "test-tenant",
        "stream_name": STREAM_KEY,
        "payload": {
            "task_id": name,
            "org_id": "test-tenant",
            "graph_type": kind,
            "description": "synthetic",
            **extra,
        },
        "retry_count": 3,
    }


class Connection:
    """Synthetic cursor. Only the task-match SELECT result is supplied by the test."""

    def __init__(self):
        self.rows = []
        self.writes = []
        self.org = None
        self.eligible = set()
        self.checked = []
        self.width = 0
        self.send = AsyncMock(return_value="101-1")

    @asynccontextmanager
    async def stream(self, statement, parameters, *, execution_options):
        sql = str(statement)
        assert "FOR UPDATE SKIP LOCKED" in sql
        assert "next_attempt_at <= NOW()" in sql
        assert "LIMIT" not in sql.upper()
        assert set(parameters["graphs"]) == {*worker.GRAPH_BUILDERS, "custom"}
        assert parameters["stream"] == STREAM_KEY
        assert "status IN ('pending', 'retryable')" in sql
        assert "sent_at IS NULL" in sql and "stream_message_id IS NULL" in sql
        assert "(payload ->> 'graph_type') = ANY(CAST(:graphs AS text[]))" in sql
        self.width = execution_options["yield_per"]

        async def mappings():
            for item in self.rows:
                yield item

        yield SimpleNamespace(mappings=mappings)

    async def execute(self, statement, parameters):
        sql = " ".join(str(statement).split())
        if sql.startswith("SELECT set_config"):
            self.org = parameters["org_id"]
            return None
        if "FROM swarm_task_outbox " in sql:
            pytest.fail("A capped unfiltered batch starves eligible jobs behind held rows")
        if sql.startswith("SELECT"):
            assert "FROM swarm_tasks " in sql and "FOR UPDATE SKIP LOCKED" in sql
            assert "org_id = :org_id" in sql and self.org == parameters["org_id"]
            assert "graph_type = :graph_type" in sql
            assert "status IN ('pending', 'queued')" in sql
            for column in ("started_at", "completed_at", "worker_id", "stream_message_id"):
                assert f"{column} IS NULL" in sql
            self.checked.append(parameters["task_id"])
            ready = parameters["task_id"] in self.eligible
            return SimpleNamespace(scalar_one_or_none=lambda: 1 if ready else None)
        self.writes.append((sql, parameters))
        return None

    @asynccontextmanager
    async def begin(self):
        yield self

    async def dispose(self):
        pass


@pytest.fixture
def db(monkeypatch):
    db = Connection()
    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", lambda *a, **kw: db)
    monkeypatch.setattr(
        worker, "get_redis_pool", lambda: SimpleNamespace(execute_with_retry=db.send)
    )
    return db


async def drain(limit=2):
    return await worker._publish_retryable_outbox(SimpleNamespace(database_url="stub"), limit)


async def test_held_messages_stay_intact_across_passes(db, caplog):
    malformed = [None, 0, "", "{", "[]", [], {"task_id": "missing"}, {"graph_type": "coding"}]
    db.rows = [
        *[{**row(str(i)), "payload": raw} for i, raw in enumerate(malformed)],
        *[row("legacy", kind) for kind in ("sequential", "parallel", "support", None, [])],
        row("custom", "custom"),
        row("custom", "custom", workflow_yaml="  "),
        row("custom", "custom", workflow_yaml="not a workflow"),
        row("custom", "custom", workflow_yaml="synthetic-unlogged-value: ["),
        row("custom", "custom", workflow_yaml=["invalid"]),
        {**row("org", org_id=""), "org_id": ""},
        row("bad-kind", "Coding"),
        row("null-payload", payload=None),
        row("list-payload", payload=[]),
        row("text-payload", payload="text"),
        row(
            "custom",
            "custom",
            workflow_yaml="name: x\nnodes: [{id: a, type: passthrough}]\nentry_node: absent",
        ),
        {**row("wrong-task"), "task_id": "different"},
        {**row("wrong-org"), "org_id": "other"},
        {**row("wrong-stream"), "stream_name": "other"},
    ]
    db.eligible = {entry["task_id"] for entry in db.rows}
    before = deepcopy(db.rows)
    for _ in range(2):
        assert await drain() == 0
    assert db.width == 2
    assert "synthetic-unlogged-value" not in caplog.text
    assert db.rows == before
    assert db.checked == []
    assert db.writes == []
    db.send.assert_not_awaited()


async def test_held_pages_do_not_starve_valid_jobs_or_bypass_limit(db):
    db.rows = [
        *[row(str(i), "sequential") for i in range(5)],
        row("stale"),
        row("active"),
        row("done"),
        row("selected", "project"),
        row("workflow", "custom", workflow_yaml="name: demo\nnodes: [{id: a, type: passthrough}]"),
        row("next", "billing"),
    ]
    db.eligible = {"selected", "workflow", "next"}
    before = deepcopy(db.rows)
    assert await drain() == 2
    assert db.width == 2
    assert db.rows == before
    assert db.checked == ["stale", "active", "done", "selected", "workflow"]
    assert db.send.await_count == 2
    for call, accepted in zip(db.send.await_args_list, before[-3:-1], strict=True):
        command, stream, fields = call.args
        assert (command, stream) == ("xadd", STREAM_KEY)
        assert json.loads(fields["data"]) == accepted["payload"]
    assert len(db.writes) == 4
    for sql, values in db.writes:
        assert "retry_count =" not in sql
        assert values.get("outbox_id") or values.get("task_id")
        assert (values.get("outbox_id") or values["task_id"]) in {
            "outbox-selected",
            "selected",
            "outbox-workflow",
            "workflow",
        }


@pytest.mark.parametrize("kind", sorted(worker.GRAPH_BUILDERS))
async def test_fixed_graphs_preserve_the_stored_envelope(db, kind):
    item = row("valid", kind, payload={"some": ["value"]}, source="synthetic")
    db.rows = [item]
    db.eligible = {"valid"}
    assert await drain(1) == 1
    assert db.checked == ["valid"]
    assert json.loads(db.send.await_args.args[-1]["data"]) == item["payload"]


async def test_zero_capacity_does_not_attempt_republish(db):
    db.rows = [row("valid")]
    db.eligible = {"valid"}
    assert await drain(0) == 0
    assert db.width == 0
    assert db.writes == []
    db.send.assert_not_awaited()


async def test_an_actual_publish_failure_still_backs_off_once(db):
    db.rows = [row("first", "campaign"), row("second", "research")]
    db.eligible = {"first", "second"}
    db.send.side_effect = ConnectionError("test outage")
    assert await drain(1) == 0
    assert db.send.await_count == 1
    [(sql, values)] = db.writes
    assert "retry_count = retry_count + 1" in sql
    assert values["outbox_id"] == "outbox-first"
    assert values["next_attempt_at"] is not None


@pytest.mark.parametrize("kind", ["project", "puppeteer", "coding", "billing", "custom"])
@pytest.mark.parametrize("source", ["a2a", "legacy"])
def test_external_jobs_never_run_or_republish_other_kinds(kind, source):
    item = row("external", kind, source=source, org_id="a2a-external", workflow_yaml="any")
    item["org_id"] = "a2a-external"
    with pytest.raises(worker.UnroutableTaskError):
        worker._dispatch_graph(item["payload"])
    assert worker._outbox_payload(item) is None


def test_a2a_requires_its_original_scope_and_an_explicit_research_kind():
    item = row("external", "research", source="a2a")
    with pytest.raises(worker.UnroutableTaskError):
        worker._dispatch_graph(item["payload"])
    item["org_id"] = item["payload"]["org_id"] = "a2a-external"
    assert worker._outbox_payload(item) == item["payload"]
