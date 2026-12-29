"""Only named gateway events can create tasks. Preserve the original input cap."""

from unittest.mock import AsyncMock, call, patch

import pytest

from nexus_api.routers import approvals

WARNING = "Skipping wave event without a supported graph mapping"


@pytest.mark.parametrize(
    "event",
    [
        {},
        {"type": "other"},
        {"type": ["escalation"]},
        None,
        {
            "type": "sla_breach",
            "payload": {
                "graph_type": "research",
                "recipient": "review@example.invalid",
                "assigned_agent_ids": ["fixture"],
            },
        },
    ],
)
async def test_unmapped_events_only_warn(event):
    events = [event] * approvals.MAX_TASKS_PER_WAVE + [{"type": "escalation"}]
    with (
        patch.object(approvals, "tenant_session") as session,
        patch.object(approvals, "enqueue_task", new_callable=AsyncMock) as enqueue,
        patch.object(approvals.manager, "broadcast_to_org", new_callable=AsyncMock) as notify,
        patch.object(approvals._wave_logger, "warning") as warning,
    ):
        await approvals._handle_wave({"events": events}, org_id="fixture-org")
    assert warning.call_args_list == [call(WARNING)] * approvals.MAX_TASKS_PER_WAVE
    session.assert_not_called()
    enqueue.assert_not_awaited()
    notify.assert_not_awaited()


async def test_crm_mapping_alone_cannot_authorize_wave_email():
    with (
        patch.dict(approvals._EVENT_TYPE_TO_GRAPH, {"sla_breach": "crm"}),
        patch.object(approvals, "tenant_session") as session,
        patch.object(approvals.manager, "broadcast_to_org", new_callable=AsyncMock) as notify,
        patch.object(approvals._wave_logger, "warning") as warning,
    ):
        await approvals._handle_wave({"events": [{"type": "sla_breach"}]}, org_id="fixture-org")
    warning.assert_called_once_with(WARNING)
    session.assert_not_called()
    notify.assert_not_awaited()


async def test_mixed_wave_keeps_named_events_only():
    names = ["pr_review_requested", "unknown", "ci_failure", "escalation", "sla_breach"]
    wave = {"events": [{"type": name} for name in names], "source": "fixture"}
    with (
        patch.object(approvals, "tenant_session") as session,
        patch.object(approvals, "enqueue_task", new_callable=AsyncMock) as enqueue,
        patch.object(approvals.manager, "broadcast_to_org", new_callable=AsyncMock) as notify,
        patch.object(approvals._wave_logger, "warning") as warning,
    ):
        await approvals._handle_wave(wave, org_id="fixture-org")
    assert warning.call_args_list == [call(WARNING), call(WARNING)]
    session.assert_called_once_with(org_id="fixture-org")
    tasks = [c.args[1] for c in enqueue.await_args_list]
    assert [t.graph_type for t in tasks] == ["coding", "coding", "research"]
    assert all(t.org_id == "fixture-org" for t in tasks)
    assert all(c.kwargs["source"] == "fixture" for c in enqueue.await_args_list)
    session.return_value.__aenter__.return_value.commit.assert_awaited_once()
    notify.assert_awaited_once_with(
        "fixture-org", {"type": "wave_incoming", "source": "fixture", "task_count": 3}
    )
