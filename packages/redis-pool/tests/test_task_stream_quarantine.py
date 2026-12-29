"""Missing and undecodable task data require a minimal receipt before acknowledgement."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

from selva_redis_pool import task_stream as tasks

GOOD = ("2-0", {"data": '{"task_id":"example","graph_type":"research"}'})
EXPECTED = [("2-0", {"task_id": "example", "graph_type": "research"})]


@pytest.fixture(params=["fresh", "reclaim"])
def receive(request, monkeypatch):
    async def run(entry, *, stream=tasks.STREAM_KEY, outcomes=None):
        client = SimpleNamespace(
            xreadgroup=AsyncMock(return_value=[(stream, [entry, GOOD])]),
            xautoclaim=AsyncMock(return_value=("0-0", [entry, GOOD], ["0-1"])),
        )
        execute = AsyncMock(side_effect=outcomes or ["3-0", 1])
        pool = SimpleNamespace(client=AsyncMock(return_value=client), execute_with_retry=execute)
        monkeypatch.setattr(tasks, "get_redis_pool", lambda: pool)
        consumer = tasks.TaskStreamConsumer(stream, "group", "test")
        if request.param == "fresh":
            result = await consumer.read(count=2)
        else:
            result = await consumer.claim_stalled()
        return result, execute.await_args_list

    return run


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"other": "synthetic-marker"},
        {"data": '{"org_id":"synthetic-marker",'},
        {"data": ""},
        {"data": None},
        {"data": []},
        {"data": b"\xff"},
    ],
)
async def test_malformed_entry_leaves_only_a_reference_before_ack(receive, fields, caplog):
    result, calls = await receive(("1-0", fields))
    assert result == EXPECTED
    write, ack = calls
    assert write.args[:2] == ("xadd", tasks.DLQ_KEY)
    assert len(write.args) == 3 and write.kwargs == {"max_retries": 0}
    assert list(write.args[2]) == ["data"]
    assert json.loads(write.args[2]["data"]) == {
        "original_id": "1-0",
        "error": "Malformed task stream data",
    }
    assert ack == call("xack", tasks.STREAM_KEY, "group", "1-0")
    assert "synthetic-marker" not in caplog.text


@pytest.mark.parametrize(
    "reply", [None, False, "", "3-0\n", "not-an-id", ConnectionError("marker")]
)
async def test_unconfirmed_receipt_never_acks_or_blocks_valid_neighbors(receive, reply, caplog):
    result, calls = await receive(("1-0", {"data": "{"}), outcomes=[reply])
    assert result == EXPECTED
    assert [item.args[0] for item in calls] == ["xadd"]
    assert "marker" not in caplog.text


async def test_ack_failure_does_not_discard_the_next_entry(receive, caplog):
    result, calls = await receive(("1-0", {}), outcomes=["3-0", ConnectionError("marker")])
    assert result == EXPECTED
    assert [item.args[0] for item in calls] == ["xadd", "xack"]
    assert "marker" not in caplog.text


@pytest.mark.parametrize(
    "entry,stream",
    [
        ((None, None), tasks.STREAM_KEY),
        (("marker", {"data": "bad"}), tasks.STREAM_KEY),
        (("1-0\n", {"data": "bad"}), tasks.STREAM_KEY),
        (("1-0", {"data": "bad"}), "other-marker"),
    ],
)
async def test_ambiguous_reference_does_not_enter_the_shared_dlq(receive, entry, stream, caplog):
    result, calls = await receive(entry, stream=stream)
    assert result == EXPECTED
    assert calls == []
    assert "marker" not in caplog.text


@pytest.mark.parametrize("data", [None, [], {}, "text", {"org_id": "synthetic-marker"}])
async def test_decoded_data_still_belongs_to_the_consumer(receive, data):
    result, calls = await receive(("1-0", {"data": json.dumps(data)}))
    assert result == [("1-0", data), *EXPECTED]
    assert calls == []
