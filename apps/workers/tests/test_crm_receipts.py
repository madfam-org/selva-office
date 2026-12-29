"""The CRM graph needs a reviewed draft and a real mail-tool acknowledgement."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from selva_permissions.types import PermissionLevel
from selva_tools.base import ToolResult
from selva_workers.graphs import crm

ADDRESS = "recipient@example.test"
DRAFT = "<p>Here is your requested update.</p>"
DECISION = {"approved": True, "approval_request_id": "review-7"}


def _draft(**changes: object) -> dict:
    return {
        "task_id": "draft-7",
        "messages": [],
        "org_id": "org-test",
        "crm_action": "email",
        "recipient": ADDRESS,
        "contact_name": "Sample",
        "draft_content": DRAFT,
        "status": "drafted",
        "playbook": {"name": "Hot lead", "require_approval": False},
        **changes,
    }


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    monkeypatch.delenv("PHYND_CRM_URL", raising=False)
    tool = MagicMock()
    tool.execute = AsyncMock(
        return_value=ToolResult(success=True, data={"to": ADDRESS, "email_id": "mail-17"})
    )
    with (
        patch("selva_workers.event_emitter.emit_event", new=AsyncMock()),
        patch("selva_tools.builtins.marketing_tools.SendMarketingEmailTool", return_value=tool),
        patch(
            "selva_workers.graphs.base.check_permission",
            return_value=MagicMock(level=PermissionLevel.ALLOW),
        ),
        patch.object(crm, "_emit_playbook_sent_safe") as emit,
        patch("madfam_inference.adapters.crm.PhyndCRMAdapter") as adapter,
    ):
        yield SimpleNamespace(send=tool.execute, emit=emit, adapter=adapter)


def _reviewed() -> dict:
    with patch.object(crm, "interrupt", return_value=DECISION):
        return crm.approval_gate(_draft())


@pytest.mark.parametrize(
    "playbook", [None, {"require_approval": False}, {"require_approval": True}]
)
def test_graph_always_stops_for_exact_review(mail: SimpleNamespace, playbook: dict | None) -> None:
    graph = crm.build_crm_graph().compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "test-review"}}
    with (
        patch("selva_workers.inference.get_model_router"),
        patch("selva_workers.inference.call_llm", new=AsyncMock(return_value=DRAFT)),
        patch("selva_workers.prompts.build_experience_context", new=AsyncMock(return_value="")),
    ):
        state = graph.invoke(_draft(playbook=playbook, draft_content=None), config)
    mail.send.assert_not_awaited()
    request = state["__interrupt__"][0].value
    assert request["review_kind"] == "crm_email"
    assert request["action_category"] == "email_send"
    assert request["recipient"] == ADDRESS
    assert request["subject"] == "Oportunidad para Sample"
    assert request["draft_content"] == DRAFT
    with crm.current_email_review(_reviewed()["approved_email"], float("inf")):
        state = graph.invoke(Command(resume=DECISION), config)
    mail.send.assert_awaited_once()
    args = mail.send.await_args.kwargs
    assert args["to_email"] == ADDRESS and args["body_html"] == DRAFT
    assert args["subject"] == request["subject"]
    assert args["org_id"] == "org-test"
    assert state["status"] == "completed"
    assert state["result"]["email_sent"] is True
    assert state["result"]["message_id"] == "mail-17"
    assert state["result"].get("delivered") is not True


@pytest.mark.parametrize(
    "decision",
    [
        None,
        False,
        {"approved": True},
        {**DECISION, "feedback": "Change the text"},
        {"approved": "true", "approval_request_id": "r"},
        {"approved": 1, "approval_request_id": "r"},
        {"approved": False, "approval_request_id": "r"},
        {"approved": True, "approval_request_id": " "},
    ],
)
def test_review_must_be_explicit(mail: SimpleNamespace, decision: object) -> None:
    with patch.object(crm, "interrupt", return_value=decision):
        result = crm.send(crm.approval_gate(_draft()))
    assert result["status"] != "completed"
    mail.send.assert_not_awaited()


@pytest.mark.parametrize(
    "changes",
    [
        {"recipient": None},
        {"org_id": ""},
        {"task_id": ""},
        {"recipient": "unknown@example.com"},
        {"recipient": "not an address"},
        {"recipient": "a" * 65 + "@example.test"},
        {"recipient": "a@b.c\n"},
        {"recipient": "a..b@c.test"},
        {"recipient": "a@c..test"},
        {"recipient": "a@b.com,c@d.com"},
        {"contact_email": "someone-else@example.test"},
        {"draft_content": ""},
        {"draft_content": " \n "},
        {"draft_content": "<p>&nbsp;</p>"},
        {"draft_content": "[LLM unavailable: missing]"},
        {"draft_content": None},
        {"crm_action": "note"},
        {"contact_name": "Example\nBcc: extra@example.test"},
    ],
)
def test_bad_input_never_reaches_a_reviewer_or_mail(mail: SimpleNamespace, changes: dict) -> None:
    with patch.object(crm, "interrupt", return_value=DECISION) as review:
        state = crm.approval_gate(_draft(**changes))
    review.assert_not_called()
    assert state["status"] == "error"
    mail.send.assert_not_awaited()


@pytest.mark.parametrize(
    "changes",
    [
        {"recipient": "other@example.test"},
        {"contact_email": "changed@example.test"},
        {"contact_name": "Changed"},
        {"draft_content": "<p>Changed</p>"},
        {"status": "drafted"},
        {"approval_request_id": None},
        {"crm_action": "update"},
        {"task_id": "draft-8"},
        {"org_id": "other-org"},
    ],
)
def test_cannot_change_an_approved_email(mail: SimpleNamespace, changes: dict) -> None:
    state = _reviewed()
    result = crm.send({**state, **changes})
    assert result["status"] != "completed"
    mail.send.assert_not_awaited()
    mail.emit.assert_not_called()


def test_no_approval_on_direct_send(mail: SimpleNamespace) -> None:
    assert crm.send(_draft(status="approved"))["status"] != "completed"
    mail.send.assert_not_awaited()


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"to": ADDRESS},
        {"to": ADDRESS, "email_id": ""},
        {"to": ADDRESS, "email_id": "unknown"},
        {"to": ADDRESS, "email_id": "  "},
        {"to": ADDRESS, "email_id": True},
        {"to": ADDRESS, "email_id": "receipt\n"},
        {"to": "wrong@example.test", "email_id": "mail-9"},
    ],
)
def test_unconfirmed_send_stops_before_crm_and_attribution(
    data: dict, mail: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PHYND_CRM_URL", "https://crm.example.test")
    mail.send.return_value = ToolResult(success=True, data=data)
    approved = _reviewed()
    with crm.current_email_review(approved["approved_email"], float("inf")):
        state = crm.send({**approved, "contact_id": "person-1"})
    assert state["status"] == "error"
    assert "email_sent" not in state["result"] and "delivered" not in state["result"]
    assert state["result"]["submission"] == "unconfirmed"
    assert state["result"]["retryable"] is False
    assert "message_id" not in state["result"]
    mail.send.assert_awaited_once()
    mail.emit.assert_not_called()
    mail.adapter.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"org_id": ""},
        {"task_id": ""},
        {"recipient": "unknown@example.com"},
        {"recipient": None},
        {"crm_action": "call"},
        {"contact_email": "other@example.test"},
    ],
)
def test_invalid_dispatch_stops_before_enrichment_and_inference(
    mail: SimpleNamespace,
    changes: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PHYND_CRM_URL", "https://crm.example.test")
    graph = crm.build_crm_graph().compile()
    with patch("selva_workers.inference.get_model_router") as inference:
        result = graph.invoke(_draft(**changes))
    assert result["status"] == "error"
    assert not result.get("__interrupt__")
    inference.assert_not_called()
    mail.adapter.assert_not_called()
    mail.send.assert_not_awaited()


@pytest.mark.parametrize("mode", ["no_live_review", "expired", "closed", "changed", "reuse"])
def test_graph_checkpoint_cannot_authorize_a_submission(mode: str, mail: SimpleNamespace) -> None:
    approved = _reviewed()
    expected = dict(approved["approved_email"])
    if mode == "changed":
        expected["recipient"] = "different@example.test"
    if mode == "no_live_review":
        assert crm.send(approved)["status"] == "error"
    else:
        deadline = 0 if mode == "expired" else float("inf")
        with crm.current_email_review(expected, deadline) as review:
            if mode == "closed":
                review.close()
            if mode == "reuse":
                assert crm.send(approved)["status"] == "completed"
            assert crm.send(approved)["status"] == "error"
    assert mail.send.await_count == int(mode == "reuse")


def test_contradictory_tool_result_is_unconfirmed(mail: SimpleNamespace) -> None:
    approved = _reviewed()
    mail.send.return_value = ToolResult(
        success=True, data={"to": ADDRESS, "email_id": "sent-1"}, error="Provider error"
    )
    with crm.current_email_review(approved["approved_email"], float("inf")):
        result = crm.send(approved)
    assert result["status"] == "error"
    assert result["result"]["submission"] == "unconfirmed"
    mail.emit.assert_not_called()
    mail.adapter.assert_not_called()
