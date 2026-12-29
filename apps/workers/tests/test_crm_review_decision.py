"""Exercise the real review pause against a synthetic tenant-scoped approval reader."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from selva_permissions.types import PermissionLevel
from selva_tools.base import ToolResult
from selva_workers.__main__ import run_graph_with_interrupts
from selva_workers.graphs.crm import build_crm_graph
from selva_workers.interrupt_handler import ApprovalResponse, InterruptHandler


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "approved",
        "denied",
        "incomplete",
        "wrong_id",
        "feedback",
        "expired",
        "wrong_agent",
        "wrong_category",
        "changed",
        "missing_marker",
        "service_actor",
        "missing_time",
        "outside_tenant",
    ],
)
async def test_review_requires_matching_committed_human_decision(
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PHYND_CRM_URL", raising=False)
    email = "reader@example.test"
    handler = InterruptHandler(
        nexus_api_url="https://approvals.example.test",
        auth_headers={"X-Test": "test"},
        org_id="tenant",
    )
    graph = build_crm_graph().compile(checkpointer=InMemorySaver())
    state = {
        "task_id": "task",
        "agent_id": "agent",
        "org_id": "tenant",
        "messages": [],
        "crm_action": "email",
        "recipient": email,
        "playbook": {"require_approval": False},
    }
    create = AsyncMock(return_value="review-1")
    sent = AsyncMock(
        return_value=ToolResult(success=True, data={"to": email, "email_id": "sent-7"})
    )
    get_count = 0

    async def committed(url: str, **kwargs: object) -> httpx.Response:
        nonlocal get_count
        get_count += 1
        assert url == "https://approvals.example.test/api/v1/approvals/review-1"
        assert get_count <= 2
        payload = create.await_args.kwargs["payload"]
        data: dict = {
            "id": "review-1",
            "agent_id": "agent",
            "action_category": "email_send",
            "action_type": "email_send",
            "responded_by": "user",
            "status": "approved",
            "responded_at": "2026-01-01T10:00:00Z",
            "payload": {**payload, "reviewed_crm_email": True},
        }
        if get_count == 1:
            data.update(status="pending", payload=payload, responded_by=None, responded_at=None)
        elif case == "denied":
            data.update(status="denied", payload=payload)
        elif case == "feedback":
            data["feedback"] = "Please change the draft"
        elif case == "expired":
            data["status"] = "expired"
        elif case == "wrong_id":
            data["id"] = "other-review"
        elif case == "wrong_agent":
            data["agent_id"] = "other-agent"
        elif case == "wrong_category":
            data["action_category"] = "api_call"
        elif case == "changed":
            data["payload"]["recipient"] = "someone-else@example.test"
        elif case == "missing_marker":
            data["payload"].pop("reviewed_crm_email")
        elif case == "incomplete":
            data["responded_by"] = ""
        elif case == "missing_time":
            data["responded_at"] = None
        elif case == "service_actor":
            data["responded_by"] = "service:worker"

        return httpx.Response(
            404 if case == "outside_tenant" else 200, json=data, request=httpx.Request("GET", url)
        )

    with (
        patch.object(handler, "create_approval_request", create),
        patch.object(
            handler,
            "_wait_via_redis",
            new=AsyncMock(return_value=ApprovalResponse(request_id="review-1", result="approved")),
        ) as notification,
        patch.object(handler.client, "get", side_effect=committed),
        patch("selva_workers.interrupt_handler.asyncio.sleep", new=AsyncMock()),
        patch("selva_workers.__main__._publish_agent_status", new=AsyncMock()),
        patch("selva_workers.event_emitter.emit_event", new=AsyncMock()),
        patch("selva_workers.inference.get_model_router"),
        patch("selva_workers.inference.call_llm", new=AsyncMock(return_value="A draft.")),
        patch("selva_workers.prompts.build_experience_context", new=AsyncMock(return_value="")),
        patch(
            "selva_workers.graphs.base.check_permission",
            return_value=MagicMock(level=PermissionLevel.ASK),
        ),
        patch("selva_tools.builtins.marketing_tools.SendMarketingEmailTool.execute", sent),
    ):
        try:
            run = run_graph_with_interrupts(graph, state, "task", "agent", handler)
            if case in {"approved", "denied"}:
                result = await run
                assert result["status"] == ("completed" if case == "approved" else "cancelled")
            elif case == "outside_tenant":
                with pytest.raises(httpx.HTTPStatusError):
                    await run
            else:
                with pytest.raises(ValueError, match="CRM"):
                    await run
        finally:
            await handler.close()

    notification.assert_not_awaited()
    assert get_count == (1 if case == "outside_tenant" else 2)
    create.assert_awaited_once()
    assert create.await_args.kwargs["action_category"] == "email_send"
    assert create.await_args.kwargs["payload"]["task_id"] == "task"
    if case == "approved":
        sent.assert_awaited_once()
        assert sent.await_args.kwargs["org_id"] == "tenant"
    else:
        sent.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "accepted",
        "empty",
        "missing_status",
        "changed",
        "pushed",
        "denied",
        "wrong_id",
        "misleading",
        "review_missing",
    ],
)
async def test_process_task_requires_a_matching_crm_receipt(case: str) -> None:
    from selva_workers import __main__ as worker

    receipt = {
        "action": "email",
        "recipient": "reader@example.test",
        "email_sent": True,
        "submission": "accepted",
        "message_id": "msg-1",
        "email_id": "msg-1",
        "approval_request_id": "review-1",
    }
    result = {"status": "completed", "approval_request_id": "review-1", "result": receipt}
    expected = "failed"
    if case == "accepted":
        expected = "completed"
    elif case == "missing_status":
        result.pop("status")
    elif case == "empty":
        result["result"] = {}
    elif case == "changed":
        receipt["recipient"] = "other@example.test"
    elif case == "wrong_id":
        receipt["email_id"] = "msg-2"
    elif case == "review_missing":
        result.pop("approval_request_id")
    elif case == "pushed":
        result["status"] = "pushed"
    elif case == "misleading":
        receipt["delivered"] = True
    elif case == "denied":
        expected = "cancelled"
        result = {"status": "cancelled", "result": {"submission": "denied", "email_sent": False}}
    with (
        patch.object(worker, "_update_task_status", new=AsyncMock(return_value=True)) as update,
        patch.object(worker, "_emit_event", new=AsyncMock()) as events,
        patch.object(worker, "_publish_agent_status", new=AsyncMock()),
        patch.object(worker, "_fetch_agent_skills", new=AsyncMock(return_value=[])),
        patch.object(worker, "run_graph_with_interrupts", new=AsyncMock(return_value=result)),
        patch.object(worker, "InterruptHandler", return_value=AsyncMock()),
    ):
        await worker.process_task(
            {
                "task_id": "task-1",
                "graph_type": "crm",
                "org_id": "tenant",
                "assigned_agent_ids": ["agent-1"],
                "description": "Synthetic message",
                "payload": {"recipient": "reader@example.test"},
            }
        )
    assert update.await_args.args[2] == expected
    assert events.await_args.kwargs.get("event_type") == f"task.{expected}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phase", ["too_short", "waiting", "before_send", "in_flight", "lost_reply"]
)
async def test_no_abandoned_crm_resume_or_repeated_submission(phase: str) -> None:
    import asyncio
    import threading
    from types import SimpleNamespace

    from langgraph.types import Command

    from selva_workers.graphs import crm

    state = {
        "task_id": "task",
        "org_id": "tenant",
        "messages": [],
        "recipient": "reader@example.test",
        "draft_content": "Hello.",
    }
    preview = crm._review(state)
    assert preview is not None
    stopping = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    sent = 0
    resumed = False

    async def send(**kwargs: object) -> ToolResult:
        nonlocal sent
        sent += 1
        if phase in {"in_flight", "lost_reply"}:
            loop.call_soon_threadsafe(stopping.set)
            assert release.wait(3)
        if phase == "lost_reply":
            raise TimeoutError("No response")
        return ToolResult(success=True, data={"email_id": "receipt", "to": kwargs["to_email"]})

    def invoke(value: object, config: dict) -> dict:
        nonlocal resumed
        if not isinstance(value, Command):
            return {}
        resumed = True
        if phase == "before_send":
            loop.call_soon_threadsafe(stopping.set)
            assert release.wait(3)
        with patch.object(crm, "interrupt", return_value=value.resume):
            approved = crm.approval_gate(state)
        return dict(crm.send(approved))

    async def decision(*args: object) -> ApprovalResponse:
        if phase == "waiting":
            stopping.set()
            await asyncio.Event().wait()
        return ApprovalResponse(result="approved", request_id="review-1")

    def snapshot(config: dict) -> SimpleNamespace:
        step = SimpleNamespace(interrupts=[SimpleNamespace(value=preview)])
        return SimpleNamespace(next=() if resumed else ("review",), tasks=[step])

    handler = MagicMock(
        org_id="tenant",
        default_timeout=300,
        create_approval_request=AsyncMock(return_value="review-1"),
        wait_for_crm_review=AsyncMock(side_effect=decision),
    )
    graph = SimpleNamespace(invoke=invoke, get_state=snapshot)
    with (
        patch(
            "selva_workers.__main__.get_task_timeout",
            return_value=2 if phase == "too_short" else 120,
        ),
        patch("selva_workers.__main__._publish_agent_status", new=AsyncMock()),
        patch("selva_workers.event_emitter.emit_event", new=AsyncMock()),
        patch.object(crm, "_emit_playbook_sent_safe"),
        patch(
            "selva_workers.graphs.base.check_permission",
            return_value=MagicMock(level=PermissionLevel.ASK),
        ),
        patch(
            "selva_tools.builtins.marketing_tools.SendMarketingEmailTool.execute", side_effect=send
        ),
    ):
        worker = asyncio.create_task(
            run_graph_with_interrupts(graph, state, "task", "agent", handler)
        )
        if phase == "too_short":
            with pytest.raises(TimeoutError):
                await worker
            handler.create_approval_request.assert_not_awaited()
            return
        try:
            await asyncio.wait_for(stopping.wait(), 3)
            worker.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
        if phase == "waiting":
            with pytest.raises(asyncio.CancelledError):
                await worker
        else:
            assert not worker.done()
            result = await asyncio.wait_for(worker, 3)
            if phase == "in_flight":
                assert result["result"]["submission"] == "accepted"
            elif phase == "lost_reply":
                assert result["result"]["submission"] == "unconfirmed"
                assert result["result"]["retryable"] is False
            else:
                assert result["status"] == "error"
    assert sent == int(phase in {"in_flight", "lost_reply"})
