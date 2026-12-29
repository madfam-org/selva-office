"""Tests for the CRM workflow graph."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from selva_tools.base import ToolResult


class TestCRMGraphStructure:
    """CRM graph has correct nodes and edges."""

    def test_graph_has_expected_nodes(self) -> None:
        from selva_workers.graphs.crm import build_crm_graph

        graph = build_crm_graph()
        node_names = set(graph.nodes.keys())
        assert "fetch_context" in node_names
        assert "draft_communication" in node_names
        assert "approval_gate" in node_names
        assert "send" in node_names

    def test_graph_compiles(self) -> None:
        from selva_workers.graphs.crm import build_crm_graph

        graph = build_crm_graph()
        compiled = graph.compile()
        assert compiled is not None

    def test_crm_state_fields(self) -> None:
        from selva_workers.graphs.crm import CRMState

        annotations = CRMState.__annotations__
        assert "draft_content" in annotations
        assert "recipient" in annotations
        assert "crm_action" in annotations


class TestFetchContext:
    """fetch_context() gathers CRM data for the recipient."""

    def test_context_without_phynd(self) -> None:
        from selva_workers.graphs.crm import fetch_context

        result = fetch_context(
            {
                "messages": [],
                "task_id": "task",
                "org_id": "tenant",
                "recipient": "user@example.com",
                "crm_action": "email",
            }
        )

        assert result["status"] == "fetching_context"
        assert result["recipient"] == "user@example.com"
        assert len(result["messages"]) == 1
        assert "CRM context fetched" in result["messages"][0].content

    def test_context_does_not_invent_history(self) -> None:
        from selva_workers.graphs.crm import fetch_context

        result = fetch_context(
            {
                "messages": [],
                "task_id": "task",
                "org_id": "tenant",
                "recipient": "test@co.com",
            }
        )

        msg = result["messages"][0]
        crm_ctx = msg.additional_kwargs.get("crm_context", {})
        assert "contact_history" in crm_ctx
        assert crm_ctx["contact_history"] == []
        assert crm_ctx["history_unavailable"] is True

    def test_no_default_recipient(self) -> None:
        from selva_workers.graphs.crm import fetch_context

        result = fetch_context({"messages": [], "task_id": "task", "org_id": "tenant"})
        assert result["status"] == "error"
        assert not result.get("recipient")

    def test_with_phynd_configured(self) -> None:
        """Missing history does not invent meetings."""
        from selva_workers.graphs.crm import fetch_context

        with (
            patch.dict("os.environ", {"PHYND_CRM_URL": "https://crm.example.test"}),
            patch("madfam_inference.adapters.crm.PhyndCRMAdapter", side_effect=RuntimeError),
        ):
            result = fetch_context(
                {
                    "messages": [],
                    "task_id": "task",
                    "org_id": "tenant",
                    "recipient": "phynd-user@test.com",
                }
            )

        assert result["messages"][-1].additional_kwargs["crm_context"]["contact_history"] == []
        assert result["status"] == "fetching_context"


class TestDraftCommunication:
    """draft_communication() produces a draft for approval."""

    def test_no_synthetic_draft_without_llm(self) -> None:
        from selva_workers.graphs.crm import draft_communication

        with patch("selva_workers.inference.get_model_router", side_effect=RuntimeError):
            result = draft_communication({"messages": [], "recipient": "user@example.test"})
        assert result["status"] == "error"
        assert not result.get("draft_content")

    def test_draft_message_added(self) -> None:
        from selva_workers.graphs.crm import draft_communication

        with (
            patch("selva_workers.inference.get_model_router"),
            patch("selva_workers.prompts.build_experience_context", new=AsyncMock(return_value="")),
            patch(
                "selva_workers.inference.call_llm", new=AsyncMock(return_value="A requested update")
            ),
        ):
            result = draft_communication({"messages": [], "recipient": "user@example.test"})
        assert result["status"] == "drafted"
        assert result["draft_content"] == "A requested update"
        assert "Draft" in result["messages"][0].content


class TestApprovalGate:
    """approval_gate() uses interrupt() for HITL review."""

    def test_approved_sets_status(self) -> None:
        from selva_workers.graphs.crm import approval_gate

        with patch(
            "selva_workers.graphs.crm.interrupt",
            return_value={"approved": True, "approval_request_id": "approved-1"},
        ):
            result = approval_gate(
                {
                    "messages": [],
                    "draft_content": "Hello",
                    "task_id": "review-task",
                    "org_id": "review-org",
                    "recipient": "test@co.com",
                    "crm_action": "email",
                }
            )

        assert result["status"] == "approved"

    def test_denied_sets_status(self) -> None:
        from selva_workers.graphs.crm import approval_gate

        with patch(
            "selva_workers.graphs.crm.interrupt",
            return_value={"approved": False, "feedback": "Tone is wrong"},
        ):
            result = approval_gate(
                {
                    "messages": [],
                    "draft_content": "Hello",
                    "task_id": "review-task",
                    "org_id": "review-org",
                    "recipient": "test@co.com",
                    "crm_action": "email",
                }
            )

        assert result["status"] == "denied"
        assert "Tone is wrong" in result["messages"][-1].content


class TestSendNode:
    """send() executes the outbound CRM action."""

    def test_skips_if_denied(self) -> None:
        from selva_workers.graphs.crm import send

        result = send(
            {
                "messages": [],
                "recipient": "user@test.com",
                "crm_action": "email",
                "status": "denied",
            }
        )

        assert result["status"] == "cancelled"

    def test_permission_deny_blocks(self) -> None:
        from selva_workers.graphs.crm import send

        mock_result = MagicMock()
        with patch("selva_workers.graphs.base.check_permission") as mock_check:
            from selva_permissions.types import PermissionLevel

            mock_result.level = PermissionLevel.DENY
            mock_check.return_value = mock_result

            result = send(
                {
                    "messages": [],
                    "recipient": "user@test.com",
                    "crm_action": "email",
                    "status": "approved",
                }
            )

        assert result["status"] == "blocked"

    def test_permission_alone_cannot_approve_an_empty_draft(self) -> None:
        from selva_permissions.types import PermissionLevel
        from selva_workers.graphs.crm import send

        with patch(
            "selva_workers.graphs.base.check_permission",
            return_value=MagicMock(level=PermissionLevel.ALLOW),
        ):
            result = send({"messages": [], "recipient": "user@example.test", "status": "approved"})

        assert result["status"] == "error"
        assert result["result"]["email_sent"] is False
        assert "message_id" not in result["result"]


class TestCRMRegistration:
    """CRM graph builder is importable."""

    def test_crm_in_graph_builders(self) -> None:
        from selva_workers.graphs.crm import build_crm_graph

        graph = build_crm_graph()
        assert graph is not None

    def test_crm_timeout_configured(self) -> None:
        from selva_redis_pool.timeout import DEFAULT_TIMEOUTS

        assert "crm" in DEFAULT_TIMEOUTS
        assert DEFAULT_TIMEOUTS["crm"] == 120


class TestSendTellsTheTruth:
    """A task never says an email went out when it did not."""

    @staticmethod
    def _send(outcome) -> tuple[dict, MagicMock]:  # noqa: ANN001
        from selva_permissions.types import PermissionLevel
        from selva_workers.graphs.crm import approval_gate, current_email_review, send

        tool = MagicMock()
        tool.execute = AsyncMock(**outcome)
        adapter = MagicMock()
        adapter.create_activity = AsyncMock(return_value=MagicMock(id="activity-1"))
        with (
            patch(
                "selva_workers.graphs.base.check_permission",
                return_value=MagicMock(level=PermissionLevel.ALLOW),
            ),
            patch("selva_tools.builtins.marketing_tools.SendMarketingEmailTool", return_value=tool),
            patch("madfam_inference.adapters.crm.PhyndCRMAdapter", return_value=adapter),
            patch.dict("os.environ", {"PHYND_CRM_URL": "http://crm.test"}),
        ):
            with patch(
                "selva_workers.graphs.crm.interrupt",
                return_value={"approved": True, "approval_request_id": "review-1"},
            ):
                approved = approval_gate(
                    {
                        "messages": [],
                        "recipient": "persona@example.com",
                        "contact_email": "persona@example.com",
                        "contact_id": "contact-1",
                        "crm_action": "email",
                        "draft_content": "<p>Hola</p>",
                        "status": "drafted",
                        "org_id": "org-1",
                        "task_id": "task",
                    }
                )
            with current_email_review(approved["approved_email"], float("inf")):
                result = send(approved)
        return result, adapter.create_activity

    @pytest.mark.parametrize(
        ("outcome", "reason"),
        [
            (
                {
                    "return_value": ToolResult(
                        success=False,
                        error="Not sent: this person opted out of marketing email.",
                        data={"opt_out_gate": True},
                    )
                },
                "opted out",
            ),
            ({"side_effect": RuntimeError("boom")}, "RuntimeError"),
        ],
        ids=["opted out", "crash"],
    )
    def test_an_email_that_was_not_sent(self, outcome: dict, reason: str) -> None:
        result, create_activity = self._send(outcome)
        assert result["status"] == "error"
        assert "delivered" not in result["result"]
        if reason == "opted out":
            assert result["result"]["email_sent"] is False
        else:
            assert result["result"]["submission"] == "unconfirmed"
            assert "email_sent" not in result["result"]
        assert reason in result["result"]["error"]
        assert reason in result["messages"][-1].content
        create_activity.assert_not_called()

    def test_an_email_that_was_sent_is_logged_in_the_crm(self) -> None:
        result, create_activity = self._send(
            {
                "return_value": ToolResult(
                    success=True, data={"email_id": "email-1", "to": "persona@example.com"}
                )
            }
        )
        assert result["status"] == "completed"
        assert result["result"]["phynd_activity_id"] == "activity-1"
        create_activity.assert_called_once()
