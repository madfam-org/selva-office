"""Pre-charge checks use the ordinary API with synthetic tasks and no live queue."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_api.idempotency import get_idempotency_context
from nexus_api.main import app
from nexus_api.models import Agent, ComputeTokenLedger, SwarmTask, SwarmTaskOutbox

DISPATCH = "/api/v1/swarms/dispatch"
CONTACT = "reader@example.test"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"contact_email": CONTACT},
        {"recipient": "unknown@example.com"},
        {"recipient": "unresolved"},
        {"recipient": "a" * 65 + "@example.test"},
        {"recipient": CONTACT + "\n"},
        {"recipient": CONTACT + ",other@example.test"},
        {"recipient": [CONTACT]},
        {"recipient": CONTACT, "contact_email": "other@example.test"},
        {"recipient": CONTACT, "contact_email": []},
        {"recipient": CONTACT, "crm_action": "call"},
        {"recipient": CONTACT, "contact_name": "Two\nlines"},
    ],
)
async def test_missing_or_ambiguous_address_cannot_start_a_job(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    payload: dict,
) -> None:
    with (
        patch(
            "nexus_api.routers.swarms.ComputeTokenManager", side_effect=HTTPException(409)
        ) as budget,
        patch("nexus_api.routers.swarms.get_redis_pool") as queue,
    ):
        result = await client.post(
            DISPATCH,
            headers=auth_headers,
            json={"description": "Synthetic email", "graph_type": "crm", "payload": payload},
        )
    assert result.status_code == 422
    assert "recipient" in result.json()["detail"].lower()
    budget.assert_not_called()
    queue.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("org_id", "explicit", "skills", "expected"),
    [
        pytest.param("dev-org", False, [], 422, id="no-idle-fallback"),
        pytest.param("dev-org", False, ["crm-outreach"], 422, id="no-skill-match"),
        pytest.param("foreign-org", True, [], 422, id="other-tenant"),
        pytest.param("dev-org", True, ["crm-outreach"], 409, id="explicit-tenant-agent"),
    ],
)
async def test_crm_requires_an_explicit_tenant_agent(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    org_id: str,
    explicit: bool,
    skills: list[str],
    expected: int,
) -> None:
    agent = Agent(
        id=uuid.uuid4(),
        name="Fixture",
        role="crm",
        status="idle",
        skill_ids=["crm-outreach"],
        org_id=org_id,
    )
    db_session.add(agent)
    await db_session.commit()
    body = {
        "graph_type": "crm",
        "description": "Synthetic email",
        "required_skills": skills,
        "payload": {"recipient": CONTACT},
    }
    if explicit or skills:
        body["assigned_agent_ids"] = [str(agent.id)] if explicit else []

    # Stop even the positive control before any budget or dispatch effects.
    with (
        patch(
            "nexus_api.services.tier_limits.assert_subscription_allows_dispatch",
            side_effect=HTTPException(409),
        ) as subscription,
        patch("nexus_api.routers.swarms.ComputeTokenManager") as budget,
        patch("nexus_api.routers.swarms.get_redis_pool") as queue,
    ):
        result = await client.post(DISPATCH, headers=auth_headers, json=body)
    assert result.status_code == expected
    if expected == 422:
        assert "agent" in result.json()["detail"].lower()
        subscription.assert_not_called()
    else:
        subscription.assert_called_once()
    budget.assert_not_called()
    queue.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.asyncio
async def test_matching_address_still_requires_an_agent_in_the_organization(
    client: httpx.AsyncClient, auth_headers: dict[str, str], db_session: AsyncSession
) -> None:
    with (
        patch("nexus_api.routers.swarms.ComputeTokenManager") as budget,
        patch("nexus_api.routers.swarms.get_redis_pool") as queue,
    ):
        result = await client.post(
            DISPATCH,
            headers=auth_headers,
            json={
                "graph_type": "crm",
                "description": "Synthetic email",
                "assigned_agent_ids": [str(uuid.uuid4())],
                "payload": {"recipient": CONTACT, "contact_email": CONTACT},
            },
        )
    assert result.status_code == 422
    assert "agent" in result.json()["detail"].lower()
    budget.assert_not_called()
    queue.assert_not_called()
    for table in (SwarmTask, ComputeTokenLedger, SwarmTaskOutbox):
        assert (await db_session.execute(select(table))).first() is None


@pytest.mark.asyncio
async def test_saved_crm_lookup_does_not_validate_or_execute_again(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = {
        "id": "fixture",
        "title": None,
        "description": "Earlier task",
        "graph_type": "crm",
        "assigned_agent_ids": [],
        "payload": {},
        "status": "queued",
        "kanban_status": "todo",
        "priority": "medium",
        "labels": [],
        "due_date": None,
        "creator_id": None,
        "parent_task_id": None,
        "depends_on": [],
        "created_at": "2020-01-01T00:00:00",
        "updated_at": None,
        "completed_at": None,
    }
    ctx = SimpleNamespace(is_replay=True, cached=old)
    monkeypatch.setitem(app.dependency_overrides, get_idempotency_context, lambda: ctx)
    with patch("nexus_api.routers.swarms.get_settings") as settings:
        replay = await client.post(
            DISPATCH,
            headers=auth_headers,
            json={"graph_type": "crm", "description": "Earlier task"},
        )
    assert replay.json() == old
    settings.assert_not_called()
