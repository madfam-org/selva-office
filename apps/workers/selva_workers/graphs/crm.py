"""CRM workflow graph -- fetch context, draft, approve, send."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from html import unescape
from threading import Lock
from typing import Any, TypedDict

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from selva_permissions.crm import crm_recipient

from ..event_emitter import instrumented_node
from .base import BaseGraphState
from .base import run_async as _run_async

logger = logging.getLogger(__name__)


# -- T3.2 attribution helper --------------------------------------------------


def _emit_playbook_sent_safe(
    *,
    lead_id: str,
    playbook: Any,
    task_id: str,
    to_email: str,
    utm_campaign: str,
) -> None:
    """Fire `playbook.sent` to PostHog; never raise."""
    if not lead_id:
        return
    try:
        from ..attribution import domain_of, emit_playbook_sent

        playbook_name = ""
        if isinstance(playbook, dict):
            playbook_name = str(playbook.get("name") or "")
        emit_playbook_sent(
            lead_id,
            playbook_name=playbook_name or "crm_auto",
            task_id=task_id,
            channel="email",
            recipient_domain=domain_of(to_email),
            utm_campaign=utm_campaign,
        )
    except Exception:
        logger.debug("emit_playbook_sent failed (non-fatal)", exc_info=True)


# -- State --------------------------------------------------------------------


@dataclass
class EmailReview:
    """Single-use worker permission. Never serialize this in graph checkpoints."""

    expected: dict[str, str]
    deadline: float
    _claimed: bool = False
    _lock: Lock = field(default_factory=Lock)

    def claim(self, actual: dict[str, str]) -> bool:
        with self._lock:
            if self._claimed or self.expected != actual or time.monotonic() >= self.deadline:
                return False
            self._claimed = True
            return True

    def close(self) -> None:
        with self._lock:
            self._claimed = True


_email_review: ContextVar[EmailReview | None] = ContextVar("crm_email_review", default=None)


@contextmanager
def current_email_review(expected: dict[str, str], deadline: float) -> Iterator[EmailReview]:
    """Bind the verified API decision only during this invocation."""
    review = EmailReview(dict(expected), deadline)
    token = _email_review.set(review)
    try:
        yield review
    finally:
        review.close()
        _email_review.reset(token)


def unconfirmed_email(reason: str = "CRM email send unconfirmed.") -> dict[str, Any]:
    return {"submission": "unconfirmed", "error": reason, "retryable": False}


def confirmed_email(result: dict[str, Any], recipient: object) -> bool:
    """Check the terminal receipt independently of the graph status."""
    from selva_tools.builtins.marketing_tools import confirmed_email_id

    return (
        isinstance(recipient, str)
        and bool(recipient)
        and result.get("recipient") == recipient
        and result.get("action") == "email"
        and result.get("email_sent") is True
        and result.get("submission") == "accepted"
        and not result.get("error")
        and "delivered" not in result
        and bool(confirmed_email_id(result.get("email_id")))
        and result.get("message_id") == result["email_id"]
        and isinstance(result.get("approval_request_id"), str)
        and bool(result["approval_request_id"].strip())
    )


class CRMState(BaseGraphState, TypedDict, total=False):
    """Extended state for the CRM communication workflow."""

    draft_content: str | None
    org_id: str
    approved_email: dict[str, str] | None
    recipient: str | None
    crm_action: str | None
    contact_email: str
    contact_name: str
    contact_id: str | None
    product_interest: str
    lead_score: int | None
    playbook: dict | None
    # T3.2 — attribution chain. `lead_id` is an opaque string threaded
    # from the inbound CRM webhook through to the email tool metadata so
    # PostHog events keep a single anonymous distinct_id across the funnel.
    lead_id: str
    utm_source: str
    utm_campaign: str


def _review(state: CRMState) -> dict[str, str] | None:
    recipient = crm_recipient(state)
    draft = state.get("draft_content")
    name = state.get("contact_name") or "usted"
    if not recipient:
        return None
    if not isinstance(name, str) or not name.isprintable():
        return None
    if not isinstance(draft, str) or "[llm unavailable" in draft.lower():
        return None
    # Reject whitespace and empty formatting before adding a template or signature.
    if not unescape(re.sub(r"<[^>]*>", "", draft)).strip():
        return None
    return {
        "action": "email",
        "review_kind": "crm_email",
        "recipient": recipient,
        "subject": f"Oportunidad para {name}",
        "draft_content": draft,
        "category": "email_send",
        "action_category": "email_send",
        "reasoning": "Review the recipient, subject and draft before approving this CRM email.",
    }


def _stop(state: CRMState, reason: str, *, uncertain: bool = False) -> CRMState:
    return {
        **state,
        "messages": [*state.get("messages", []), AIMessage(content=reason)],
        "status": "error",
        "result": unconfirmed_email(reason)
        if uncertain
        else {"email_sent": False, "submission": "not_sent", "error": reason, "retryable": False},
        "approved_email": None,
        "approval_request_id": None,
    }


@instrumented_node
def fetch_context(state: CRMState) -> CRMState:
    """Use only an explicit address and real history, if available."""
    messages = state.get("messages", [])
    if not state.get("org_id") or not state.get("task_id"):
        return _stop(state, "CRM email requires a scoped task.")
    recipient = crm_recipient(state)
    if recipient is None:
        return _stop(state, "CRM email requires an explicit recipient and email action.")
    crm_action = "email"

    context_data: dict = {
        "recipient": recipient,
        "action": crm_action,
    }
    contact_id: str | None = None

    # Try Phynd-CRM adapter for real data.
    try:
        import os

        phynd_url = os.environ.get("PHYND_CRM_URL")
        phynd_token = os.environ.get("PHYND_CRM_TOKEN", "")
        if phynd_url:
            from madfam_inference.adapters.crm import PhyndCRMAdapter

            adapter = PhyndCRMAdapter(base_url=phynd_url, token=phynd_token)
            profile = _run_async(adapter.get_unified_profile(recipient))
            contact_id = profile.contact.id
            activities = _run_async(adapter.list_activities("contact", contact_id))
            context_data["contact_history"] = [
                {"date": a.due_date or "", "type": a.type, "subject": a.title} for a in activities
            ]
            context_data["account_status"] = profile.billing_status
    except Exception:
        logger.debug("CRM history unavailable")
    if "contact_history" not in context_data:
        context_data.update(contact_history=[], history_unavailable=True)

    context_message = AIMessage(
        content=f"CRM context fetched for {recipient}: {len(context_data['contact_history'])} "
        f"prior interactions found.",
        additional_kwargs={"action_category": "api_call", "crm_context": context_data},
    )

    return {
        **state,
        "messages": [*messages, context_message],
        "recipient": recipient,
        "crm_action": crm_action,
        "contact_id": contact_id,
        "status": "fetching_context",
    }


@instrumented_node
def draft_communication(state: CRMState) -> CRMState:
    """Draft an email for human review or stop on unavailable inference."""
    messages = state.get("messages", [])
    recipient = state.get("recipient", "unknown")
    crm_action = state.get("crm_action", "email")

    # Gather CRM context from prior messages for the LLM prompt.
    crm_context = ""
    for msg in messages:
        kwargs = getattr(msg, "additional_kwargs", None) or {}
        if "crm_context" in kwargs:
            crm_context = str(kwargs["crm_context"])

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()

        # Retrieve experience context for prompt enrichment
        experience_ctx = ""
        try:
            from ..prompts import build_experience_context

            agent_id = state.get("agent_id", "unknown")
            description = state.get("description", "")
            experience_ctx = _run_async(
                build_experience_context(
                    agent_id=agent_id,
                    agent_role="crm",
                    task_description=description,
                )
            )
        except Exception:
            logger.debug("Failed to retrieve experience context", exc_info=True)

        locale = state.get("locale", "")
        if not locale:
            wf_vars = state.get("workflow_variables", {})
            locale = wf_vars.get("locale", "en") if isinstance(wf_vars, dict) else "en"

        skill_ctx = state.get("agent_system_prompt", "")
        if locale == "es-MX":
            base_prompt = (
                "Redacte una comunicacion profesional basada en el contexto de CRM proporcionado. "
                "Use el registro formal (usted). Redacte en espanol mexicano."
            )
        else:
            base_prompt = "Draft a professional communication based on the CRM context provided."
        parts = [p for p in [skill_ctx, experience_ctx, base_prompt] if p]
        system_prompt = "\n\n".join(parts)

        if locale == "es-MX":
            user_content = (
                f"Redacte un(a) {crm_action} para {recipient}.\nContexto CRM: {crm_context}"
            )
        else:
            user_content = f"Draft a {crm_action} for {recipient}.\nCRM context: {crm_context}"

        draft = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": user_content}],
                system_prompt=system_prompt,
                task_type="crm",
            )
        )
    except Exception:
        return _stop(state, "CRM email draft unavailable.")

    if _review({**state, "draft_content": draft}) is None:
        return _stop(state, "CRM email draft unavailable.")

    draft_message = AIMessage(
        content=f"Draft {crm_action} prepared for {recipient}.",
        additional_kwargs={
            "action_category": "email_send" if crm_action == "email" else "crm_update",
            "draft": draft,
        },
    )

    return {
        **state,
        "messages": [*messages, draft_message],
        "draft_content": draft,
        "status": "drafted",
    }


@instrumented_node
def approval_gate(state: CRMState) -> CRMState:
    """Every CRM email must pause for a decision about this exact draft."""
    review = _review(state)
    if review is None or not state.get("org_id") or not state.get("task_id"):
        return _stop(state, "CRM email requires a scoped task, recipient, subject and draft.")

    decision = interrupt(review)
    if not isinstance(decision, dict):
        return _stop(state, "Missing CRM approval decision.")

    request_id = decision.get("approval_request_id")
    if decision.get("approved") is True and str(decision.get("feedback") or "").strip():
        return _stop(state, "Deny the email to request changes.")
    if decision.get("approved") is True and isinstance(request_id, str) and request_id.strip():
        return {
            **state,
            "messages": [*state.get("messages", []), AIMessage(content="CRM email approved.")],
            "approval_request_id": request_id,
            "approved_email": {
                **review,
                "task_id": state.get("task_id", ""),
                "org_id": state.get("org_id", ""),
                "request_id": request_id,
            },
            "status": "approved",
        }

    feedback = decision.get("feedback") or "No feedback provided"
    return {
        **state,
        "messages": [
            *state.get("messages", []),
            AIMessage(content=f"CRM action denied. Feedback: {feedback}"),
        ],
        "approval_request_id": None,
        "approved_email": None,
        "status": "denied",
    }


@instrumented_node
def send(state: CRMState) -> CRMState:
    """Submit the reviewed email once and record only confirmed acceptance."""
    if state.get("status") == "denied":
        return {
            **state,
            "status": "cancelled",
            "result": {"email_sent": False, "submission": "denied", "retryable": False},
        }
    if state.get("status") == "error":
        return state

    from selva_permissions.types import PermissionLevel
    from selva_tools.builtins.marketing_tools import SendMarketingEmailTool, confirmed_email_id

    from .base import check_permission

    if check_permission(state, "email_send").level == PermissionLevel.DENY:
        return {**_stop(state, "Email send denied by permission engine."), "status": "blocked"}

    review = _review(state)
    request_id = state.get("approval_request_id")
    if (
        state.get("status") != "approved"
        or review is None
        or not request_id
        or not state.get("org_id")
        or not state.get("task_id")
        or state.get("approved_email")
        != {
            **review,
            "task_id": state.get("task_id", ""),
            "org_id": state.get("org_id", ""),
            "request_id": request_id,
        }
    ):
        return _stop(state, "Missing or stale CRM email approval.")

    permit = _email_review.get()
    approved = state.get("approved_email")
    if permit is None or approved is None or not permit.claim(approved):
        return _stop(state, "This CRM email review is no longer active.")

    recipient = review["recipient"]
    lead_id = state.get("lead_id") or ""
    campaign = state.get("utm_campaign") or "hot_lead_auto"
    effective_utm = f"{campaign}__{lead_id}" if lead_id else campaign
    try:
        result = _run_async(
            SendMarketingEmailTool().execute(
                to_email=recipient,
                subject=review["subject"],
                body_html=review["draft_content"],
                utm_campaign=effective_utm,
                lead_id=lead_id,
                org_id=state.get("org_id"),
            )
        )
    except Exception as exc:
        return _stop(
            state,
            f"CRM email send unconfirmed ({type(exc).__name__}). Check the provider.",
            uncertain=True,
        )

    if result.success is not True or result.error:
        if (
            result.success is False
            and result.error
            and isinstance(result.data, dict)
            and result.data.get("opt_out_gate") is True
        ):
            return _stop(state, result.error)
        return _stop(state, "CRM email send unconfirmed. Check the provider.", uncertain=True)
    data = result.data
    email_id = confirmed_email_id(data.get("email_id")) if isinstance(data, dict) else None
    if not email_id or not isinstance(data, dict) or data.get("to") != recipient:
        return _stop(state, "CRM email send unconfirmed. Check the provider.", uncertain=True)

    # Provider acceptance is evidence of submission. Only the provider can confirm delivery.
    send_result: dict = {
        "action": "email",
        "recipient": recipient,
        "message_id": email_id,
        "email_id": email_id,
        "email_sent": True,
        "submission": "accepted",
        "approval_request_id": request_id,
        "lead_id": lead_id,
    }
    _emit_playbook_sent_safe(
        lead_id=lead_id,
        playbook=state.get("playbook"),
        task_id=state.get("task_id", ""),
        to_email=recipient,
        utm_campaign=effective_utm,
    )

    # Log the activity in Phynd-CRM if available, now that it has happened.
    try:
        import os

        phynd_url = os.environ.get("PHYND_CRM_URL")
        phynd_token = os.environ.get("PHYND_CRM_TOKEN", "")
        contact_uuid = state.get("contact_id")
        if phynd_url and contact_uuid:
            from madfam_inference.adapters.crm import PhyndCRMAdapter

            adapter = PhyndCRMAdapter(base_url=phynd_url, token=phynd_token)
            draft = state.get("draft_content", "") or ""
            activity = _run_async(
                adapter.create_activity(
                    type="email",
                    title=f"Selva: email to {recipient}",
                    description=draft[:500],
                    entity_type="contact",
                    entity_id=contact_uuid,
                )
            )
            send_result["phynd_activity_id"] = activity.id
        elif phynd_url and not contact_uuid:
            logger.debug(
                "Phynd-CRM activity logging skipped: no contact_id resolved for %s "
                "(cold outreach or unresolved profile)",
                recipient,
            )
    except Exception:
        logger.debug("Phynd-CRM activity logging skipped (unavailable)")

    send_message = AIMessage(
        content="CRM email accepted for sending.",
        additional_kwargs={"action_category": "email_send", "send_result": send_result},
    )

    return {
        **state,
        "messages": [*state.get("messages", []), send_message],
        "approved_email": None,
        "status": "completed",
        "result": send_result,
    }


# -- Graph construction -------------------------------------------------------


def build_crm_graph() -> StateGraph:
    """Always review an email, even when a playbook launched its task."""
    graph = StateGraph(CRMState)

    graph.add_node("fetch_context", fetch_context)
    graph.add_node("draft_communication", draft_communication)
    graph.add_node("approval_gate", approval_gate)
    graph.add_node("send", send)

    graph.set_entry_point("fetch_context")
    graph.add_conditional_edges(
        "fetch_context",
        lambda s: END if s.get("status") == "error" else "draft_communication",
        [END, "draft_communication"],
    )
    graph.add_conditional_edges(
        "draft_communication",
        lambda s: END if s.get("status") == "error" else "approval_gate",
        [END, "approval_gate"],
    )
    graph.add_edge("approval_gate", "send")
    graph.add_edge("send", END)

    return graph
