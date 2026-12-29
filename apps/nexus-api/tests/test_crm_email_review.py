"""Synthetic review decisions. No mail, database connections or broadcasts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_api.models import SwarmTask
from nexus_api.routers import approvals
from nexus_api.tenant import TenantContext


def _pending() -> MagicMock:
    req = MagicMock()
    req.id, req.agent_id = uuid.uuid4(), uuid.uuid4()
    req.org_id = "sample-tenant"
    req.agent = None
    req.action_category = req.action_type = "email_send"
    req.payload = {
        "review_kind": "crm_email",
        "action": "email",
        "category": "email_send",
        "action_category": "email_send",
        "task_id": str(uuid.uuid4()),
        "review_expires_at": (datetime.now(UTC) + timedelta(seconds=90)).isoformat(),
        "recipient": "person@example.test",
        "subject": "Update",
        "draft_content": "<p>For review</p>",
        "reasoning": "Review the draft.",
    }
    req.diff = req.feedback = req.responded_at = req.responded_by = None
    req.reasoning = "Review the draft."
    req.status = "pending"
    req.urgency = "medium"
    req.created_at = datetime.now(UTC)
    return req


def _db(req: MagicMock) -> AsyncMock:
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = req
    task = MagicMock()
    task.id = (
        uuid.UUID(req.payload["task_id"])
        if req.payload.get("task_id", "").strip()
        else uuid.uuid4()
    )
    task.org_id = req.org_id
    task.status, task.graph_type = "running", "crm"
    task.assigned_agent_ids = [str(req.agent_id)]
    task.payload = {"recipient": req.payload.get("recipient")}
    task.started_at = datetime.now(UTC) - timedelta(seconds=1)
    task.completed_at = None
    db.task = task
    live = MagicMock()
    live.scalar_one_or_none.return_value = task

    def select(query: object) -> MagicMock:
        return live if "FROM swarm_tasks" in str(query) else result

    db.execute.side_effect = select
    return db


HUMAN = {"sub": "reviewer", "org_id": "sample-tenant", "roles": ["user"]}


@pytest.mark.parametrize("value", [1, "true", "1"])
def test_acknowledgement_must_be_boolean(value: object) -> None:
    with pytest.raises(ValidationError):
        approvals.ApprovalAction.model_validate({"reviewed_crm_email": value})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"sub": ""},
        {"sub": "service:worker"},
        {"sub": "service-account:client"},
        {"sub": "dev-user-00000000"},
        {"token_use": "client_credentials"},
        {"org_id": "different-tenant"},
        {"org_id": None},
        {"roles": ["worker"]},
        {"roles": ["service"]},
        {"roles": ["guest"]},
        {"roles": ["demo"]},
    ],
)
async def test_non_reviewers_cannot_mark_a_draft_approved(change: dict) -> None:
    req = _pending()
    db = _db(req)
    with pytest.raises(HTTPException) as err:
        await approvals._respond_to_request(
            str(req.id),
            "approved",
            None,
            db,
            responded_by="reviewer",
            tenant_org_id=req.org_id,
            crm_reviewer={**HUMAN, **change},
        )
    assert err.value.status_code == 403
    assert req.status == "pending"
    db.flush.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [True, False])
async def test_gateway_or_old_client_cannot_approve_without_review(legacy: bool) -> None:
    req = _pending()
    if legacy:
        req.payload.pop("review_kind")
        req.action_category = "api_call"
    db = _db(req)
    with pytest.raises(HTTPException) as err:
        await approvals._respond_to_request(
            str(req.id), "approved", None, db, responded_by="reviewer", tenant_org_id=req.org_id
        )
    assert err.value.status_code == 403
    db.flush.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field", ["recipient", "subject", "draft_content", "task_id", "review_kind"]
)
async def test_incomplete_email_cannot_be_approved(field: str) -> None:
    req = _pending()
    req.payload[field] = " "
    db = _db(req)
    with pytest.raises(HTTPException):
        await approvals._respond_to_request(
            str(req.id),
            "approved",
            None,
            db,
            responded_by="reviewer",
            tenant_org_id=req.org_id,
            crm_reviewer=HUMAN,
        )
    db.flush.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approved", "denied"])
async def test_only_explicit_human_review_writes_the_marker(decision: str) -> None:
    req = _pending()
    db = _db(req)
    with (
        patch.object(approvals.manager, "send_approval_response", new_callable=AsyncMock) as ws,
        patch.object(approvals, "notify_approval_decision", new_callable=AsyncMock),
        patch("nexus_api.routers.events.emit_event_db", new_callable=AsyncMock),
    ):
        result = await approvals._respond_to_request(
            str(req.id),
            decision,
            None,
            db,
            responded_by="reviewer",
            tenant_org_id=req.org_id,
            crm_reviewer=HUMAN if decision == "approved" else None,
        )
    assert req.status == decision
    assert (req.payload.get("reviewed_crm_email") is True) == (decision == "approved")
    locks = [
        str(call.args[0])
        for call in db.execute.await_args_list
        if "FOR UPDATE" in str(call.args[0])
    ]
    assert any("approval_requests.org_id =" in sql for sql in locks)
    if decision == "approved":
        assert any("swarm_tasks.org_id =" in sql for sql in locks)
    assert result.responded_by == "reviewer"
    assert result.payload == {"review_kind": "crm_email", "preview_required": True}
    public = ws.await_args.args[0]
    assert public["payload"] == {"review_kind": "crm_email", "preview_required": True}
    assert "person@example.test" not in str(public)


@pytest.mark.asyncio
@pytest.mark.parametrize("roles", [["guest"], ["demo"], ["service"], ["user"]])
async def test_preview_is_limited_to_the_current_tenant_reviewer(roles: list[str]) -> None:
    req = _pending()
    db = _db(req)
    response = Response()
    user = {**HUMAN, "roles": roles}
    call = approvals.get_approval_request(
        str(req.id), response=response, tenant=TenantContext(req.org_id), user=user, db=db
    )
    if roles == ["user"]:
        assert (await call).payload == req.payload
        assert "no-store" in response.headers["cache-control"]
    else:
        with pytest.raises(HTTPException):
            await call
    assert "approval_requests.org_id =" in str(db.execute.await_args_list[0].args[0])


def test_shared_feed_preserves_non_crm_requests() -> None:
    req = _pending()
    req.payload = {"subject": "Generic message"}
    response = approvals._approval_to_response(req)
    assert approvals._feed_response(response) == response


@pytest.mark.asyncio
async def test_request_preview_and_confirmed_read_through_api(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    sample_agent_id: str,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nexus_api.auth import get_current_user
    from nexus_api.main import app

    worker = {"sub": "service:worker", "roles": ["worker", "service"], "org_id": HUMAN["org_id"]}
    actor = dict(worker)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    payload = _pending().payload
    task = SwarmTask(
        id=uuid.UUID(payload["task_id"]),
        description="Synthetic CRM draft",
        org_id=HUMAN["org_id"],
        graph_type="crm",
        status="running",
        started_at=datetime.now(UTC),
        assigned_agent_ids=[sample_agent_id],
        payload={"recipient": payload["recipient"]},
    )
    db_session.add(task)
    await db_session.commit()
    base = "/api/v1/approvals/"
    with (
        patch.object(approvals.manager, "send_approval_request", new_callable=AsyncMock) as shared,
        patch.object(approvals.manager, "send_approval_response", new_callable=AsyncMock),
        patch.object(approvals, "notify_approval_decision", new_callable=AsyncMock),
        patch("nexus_api.analytics.track"),
    ):
        created = await client.post(
            base,
            headers=auth_headers,
            json={
                "agent_id": sample_agent_id,
                "action_category": "email_send",
                "action_type": "email_send",
                "payload": {**payload, "reviewed_crm_email": True},
                "reasoning": payload["reasoning"],
            },
        )
        assert created.status_code == 201
        assert created.json()["payload"] == payload
        duplicate = await client.post(
            base,
            headers=auth_headers,
            json={
                "agent_id": sample_agent_id,
                "action_category": "email_send",
                "action_type": "email_send",
                "payload": payload,
                "reasoning": payload["reasoning"],
            },
        )
        assert duplicate.status_code == 409
        ref = base + created.json()["id"]
        notice = shared.await_args.args[0]["payload"]
        assert notice == {"review_kind": "crm_email", "preview_required": True}
        assert (await client.get(base, headers=auth_headers)).json()["items"][0][
            "payload"
        ] == notice

        approve = ref + "/approve"
        review = {"reviewed_crm_email": True}
        assert (await client.post(approve, headers=auth_headers, json=review)).status_code == 403
        actor = {**HUMAN, "org_id": "different"}
        assert (await client.get(ref, headers=auth_headers)).status_code == 404
        actor = {**HUMAN, "roles": ["guest"]}
        assert (await client.get(ref, headers=auth_headers)).status_code == 403
        actor = dict(HUMAN)
        detail = await client.get(ref, headers=auth_headers)
        assert detail.status_code == 200 and detail.json()["payload"] == payload
        assert "no-store" in detail.headers["cache-control"]
        assert (await client.post(approve, headers=auth_headers, json={})).status_code == 403
        assert (await client.post(approve, headers=auth_headers, json=review)).status_code == 200
        assert (await client.post(ref + "/deny", headers=auth_headers, json={})).status_code == 409
        actor = dict(worker)
        saved = (await client.get(ref, headers=auth_headers)).json()
        assert saved["status"] == "approved"
        assert saved["responded_by"] == HUMAN["sub"] and saved["responded_at"]
        assert saved["payload"] == {**payload, **review}
        task.status = "cancelled"
        await db_session.commit()
        assert (await client.get(ref, headers=auth_headers)).status_code == 409
        actor = dict(HUMAN)
        # The record of a past decision is still accessible to the human.
        assert (await client.get(ref, headers=auth_headers)).json()["status"] == "approved"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "feedback",
        "expired",
        "missing",
        "naive",
        "finished",
        "failed",
        "running_again",
        "wrong_agent",
        "wrong_recipient",
        "wrong_org",
        "wrong_kind",
    ],
)
async def test_do_not_approve_without_a_matching_live_run(case: str) -> None:
    req = _pending()
    db = _db(req)
    if case == "expired":
        req.payload["review_expires_at"] = datetime.now(UTC).isoformat()
    if case == "missing":
        req.payload.pop("review_expires_at")
    if case == "naive":
        req.payload["review_expires_at"] = "2100-01-01T00:00:00"
    if case == "finished":
        db.task.completed_at = datetime.now(UTC)
    if case == "failed":
        db.task.status = "failed"
    if case == "running_again":
        db.task.started_at = req.created_at + timedelta(seconds=5)
    if case == "wrong_agent":
        db.task.assigned_agent_ids = [str(uuid.uuid4())]
    if case == "wrong_recipient":
        db.task.payload = {"recipient": "other@example.test"}
    if case == "wrong_org":
        db.task.org_id = "other"
    if case == "wrong_kind":
        db.task.graph_type = "research"
    with (
        pytest.raises(HTTPException) as caught,
        patch.object(approvals.manager, "send_approval_response", new_callable=AsyncMock),
        patch.object(approvals, "notify_approval_decision", new_callable=AsyncMock),
        patch("nexus_api.routers.events.emit_event_db", new_callable=AsyncMock),
    ):
        await approvals._respond_to_request(
            str(req.id),
            "approved",
            "Edit before sending" if case == "feedback" else None,
            db,
            responded_by="reviewer",
            tenant_org_id=req.org_id,
            crm_reviewer=HUMAN,
        )
    assert caught.value.status_code == 409
    assert req.status == "pending"
    assert "reviewed_crm_email" not in req.payload
    db.flush.assert_not_awaited()
