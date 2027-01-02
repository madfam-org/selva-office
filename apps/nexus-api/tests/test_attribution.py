"""Tests for T3.2 attribution closed-loop lead_id propagation.

Covers:
- `extract_lead_id` prefers explicit lead_id, falls through to deterministic hash.
- Unavailable hot-lead dispatch cannot attribute a lead or a successful task.
- Attribution uses lead_id rather than contact_email as distinct_id.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import httpx

from nexus_api.attribution import (
    EVENT_LEAD_QUALIFIED,
    EVENT_PLAYBOOK_SENT,
    domain_of,
    emit_lead_qualified,
    extract_lead_id,
)

SignEvent = Callable[..., dict[str, Any]]

# ---------------------------------------------------------------------------
# extract_lead_id
# ---------------------------------------------------------------------------


class TestExtractLeadId:
    def test_prefers_explicit_lead_id(self) -> None:
        data = {"lead_id": "lead-abc-123", "id": "other", "contact_email": "x@y.com"}
        assert extract_lead_id(data) == "lead-abc-123"

    def test_falls_back_to_contact_id(self) -> None:
        data = {"id": "contact-xyz", "contact_email": "x@y.com"}
        assert extract_lead_id(data) == "contact-xyz"

    def test_deterministic_hash_when_no_explicit_id(self) -> None:
        data = {"contact_email": "user@example.com", "activity_id": "a-42"}
        expected_digest = hashlib.sha256(b"user@example.com|a-42").hexdigest()[:32]
        assert extract_lead_id(data) == f"lead_{expected_digest}"
        # Same input → same id (retry-safe)
        assert extract_lead_id(data) == extract_lead_id(dict(data))

    def test_empty_string_lead_id_falls_through(self) -> None:
        data = {"lead_id": "   ", "id": "contact-1"}
        assert extract_lead_id(data) == "contact-1"

    def test_last_resort_fresh_uuid_is_string(self) -> None:
        result = extract_lead_id({})
        assert isinstance(result, str)
        assert len(result) >= 32


# ---------------------------------------------------------------------------
# domain_of
# ---------------------------------------------------------------------------


class TestDomainOf:
    def test_domain_of_extracts_domain(self) -> None:
        assert domain_of("user@Example.com") == "example.com"

    def test_domain_of_returns_none_for_invalid(self) -> None:
        assert domain_of("not-an-email") is None
        assert domain_of("") is None
        assert domain_of(None) is None  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# emit_lead_qualified  (PostHog integration)
# ---------------------------------------------------------------------------


class TestEmitLeadQualified:
    def test_uses_lead_id_as_distinct_id(self) -> None:
        """CRITICAL: lead_id must be distinct_id, never email."""
        captured: list[tuple] = []

        def _capture(distinct_id: str, event: str, properties: dict) -> None:
            captured.append((distinct_id, event, properties))

        with patch("nexus_api.attribution.track", side_effect=_capture):
            emit_lead_qualified(
                "lead-xyz",
                trigger_event="crm:hot_lead",
                playbook_name="Lead Response",
                task_id="task-1",
                extra={"recipient_domain": "example.com"},
            )

        assert len(captured) == 1
        distinct_id, event, properties = captured[0]
        assert distinct_id == "lead-xyz"  # NOT the email
        assert event == EVENT_LEAD_QUALIFIED
        assert properties["lead_id"] == "lead-xyz"
        assert properties["playbook"] == "Lead Response"
        assert properties["recipient_domain"] == "example.com"
        assert properties["utm_source"] == "selva"  # default

    def test_skips_when_lead_id_empty(self) -> None:
        with patch("nexus_api.attribution.track") as mock_track:
            emit_lead_qualified(
                "",
                trigger_event="x",
                playbook_name="y",
                task_id="z",
            )
            mock_track.assert_not_called()


# ---------------------------------------------------------------------------
# A rejected webhook neither qualifies a lead nor attributes a task.
# ---------------------------------------------------------------------------


async def test_unavailable_webhook_has_no_attribution(
    client: httpx.AsyncClient, signed_crm_event: SignEvent
) -> None:
    playbook = {
        "id": "fixture",
        "name": "Fixture",
        "trigger_event": "crm:hot_lead",
        "enabled": True,
        "require_approval": False,
    }
    with (
        patch("nexus_api.routers.playbooks._playbooks", {"fixture": playbook}),
        patch(
            "nexus_api.routers.crm_webhooks.tenant_session", side_effect=AssertionError
        ) as session,
        patch("nexus_api.routers.crm_webhooks.extract_lead_id") as identify,
        patch("nexus_api.routers.crm_webhooks.emit_lead_qualified") as qualify,
        patch("nexus_api.analytics.track") as track,
    ):
        for data in ({"lead_id": "fixture"}, {"contact_email": "review@example.invalid"}):
            response = await client.post(
                "/api/v1/gateway/phynd-crm",
                **signed_crm_event({"event": "lead.hot", "data": data}),
            )
            assert response.status_code == 422
        session.assert_not_called()
        identify.assert_not_called()
        qualify.assert_not_called()
        track.assert_not_called()


# ---------------------------------------------------------------------------
# Constants sanity
# ---------------------------------------------------------------------------


def test_event_name_constants_match_contract() -> None:
    """Event names must match the attribution contract exactly."""
    assert EVENT_LEAD_QUALIFIED == "lead.qualified"
    assert EVENT_PLAYBOOK_SENT == "playbook.sent"
