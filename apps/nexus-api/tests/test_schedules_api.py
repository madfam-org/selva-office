"""HTTP rules for recurring schedules and for the posts they share a queue with.

Organization administrators create, approve, list and cancel schedules of their
own organization. Members queue one-off posts; administrators approve them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_api.auth import get_current_user
from nexus_api.main import app
from nexus_api.models import Schedule, ScheduledActionRow, TaskEvent

SCHEDULES = "/api/v1/schedules/"
ACTIONS = "/api/v1/scheduled-actions/"
CAMPAIGN = "/api/v1/campaigns/schedule-social"

ADMIN = {"sub": "admin-a", "roles": [], "org_id": "org-a", "org_roles": ["admin"]}
SECOND_ADMIN = {**ADMIN, "sub": "admin-a2"}
OTHER_ORG_ADMIN = {**ADMIN, "sub": "admin-b", "org_id": "org-b"}
PLATFORM_ADMIN = {"sub": "root", "roles": [], "org_id": "org-p", "is_admin": True}
MEMBER = {"sub": "member-a", "roles": ["tactician"], "org_id": "org-a", "org_roles": ["member"]}
WORKER = {"sub": "service:worker", "roles": ["service", "worker"], "org_id": "org-a"}
GUEST = {**ADMIN, "sub": "guest", "roles": ["guest"]}
DEMO = {**ADMIN, "sub": "demo", "roles": ["demo"]}
NO_ORG = {"sub": "nobody", "roles": [], "org_id": None}
NO_ORG_PLATFORM_ADMIN = {**NO_ORG, "is_admin": True}

BODY = {
    "cron_expr": "0 9 * * MON-FRI",
    "action": "social_post",
    "payload": {"platform": "bluesky", "text": "hello"},
}

As = Callable[[dict[str, Any]], None]


@pytest.fixture
def as_user() -> Iterator[As]:
    def _set(user: dict[str, Any]) -> None:
        app.dependency_overrides[get_current_user] = lambda: user

    yield _set
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def api(client: httpx.AsyncClient, auth_headers: dict[str, str]) -> httpx.AsyncClient:
    client.headers.update(auth_headers)
    return client


async def _create(api: httpx.AsyncClient, as_user: As, user: dict[str, Any] = ADMIN) -> str:
    as_user(user)
    resp = await api.post(SCHEDULES, json=BODY)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _one_off(**extra: Any) -> dict[str, Any]:
    when = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    post = {"platform": "bluesky", "text": "hello"}
    return {"action_type": "social_post", "scheduled_for": when, "payload": post, **extra}


def _campaign(**extra: Any) -> dict[str, Any]:
    when = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    posts = [{"scheduled_for": when, "payload": {"text": "hello"}}]
    return {"sku_key": "sku", "platform": "bluesky", "posts": posts, **extra}


class TestWhoMayUseSchedules:
    @pytest.mark.parametrize("user", [ADMIN, PLATFORM_ADMIN], ids=lambda u: u["sub"])
    async def test_administrators_create(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession, user: dict[str, Any]
    ) -> None:
        schedule_id = await _create(api, as_user, user)
        row = (await db_session.execute(select(Schedule))).scalar_one()
        assert row.id == schedule_id
        assert (row.user_id, row.org_id) == (user["sub"], user["org_id"])
        assert row.hitl_status == "pending"
        assert row.hitl_decided_by is None

    @pytest.mark.parametrize(
        "user",
        [MEMBER, WORKER, GUEST, DEMO, NO_ORG, NO_ORG_PLATFORM_ADMIN],
        ids=["member", "worker", "guest", "demo", "no-org", "no-org-platform-admin"],
    )
    async def test_everyone_else_is_refused(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession, user: dict[str, Any]
    ) -> None:
        schedule_id = await _create(api, as_user)
        as_user(user)
        decision = {"decision": "approved"}
        responses = [
            await api.post(SCHEDULES, json=BODY),
            await api.get(SCHEDULES),
            await api.patch(f"{SCHEDULES}{schedule_id}/hitl", json=decision),
            await api.delete(f"{SCHEDULES}{schedule_id}"),
        ]
        assert [r.status_code for r in responses] == [403] * 4
        row = (await db_session.execute(select(Schedule))).scalar_one()
        assert row.hitl_status == "pending"

    async def test_a_token_is_required(self, client: httpx.AsyncClient) -> None:
        assert (await client.get(SCHEDULES)).status_code in (401, 403)

    async def test_schedules_stay_inside_the_organization(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession
    ) -> None:
        schedule_id = await _create(api, as_user)
        as_user(OTHER_ORG_ADMIN)
        assert (await api.get(SCHEDULES)).json() == []
        approve = await api.patch(
            f"{SCHEDULES}{schedule_id}/hitl", json={"decision": "approved"}
        )
        assert approve.status_code == 404
        assert (await api.delete(f"{SCHEDULES}{schedule_id}")).status_code == 404
        row = (await db_session.execute(select(Schedule))).scalar_one()
        assert row.hitl_status == "pending"


class TestApproval:
    async def test_an_administrator_approves_once_then_can_deny(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession
    ) -> None:
        schedule_id = await _create(api, as_user)
        as_user(SECOND_ADMIN)
        assert [s["id"] for s in (await api.get(SCHEDULES)).json()] == [schedule_id]

        for decision in ("approved", "denied"):
            resp = await api.patch(
                f"{SCHEDULES}{schedule_id}/hitl", json={"decision": decision}
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["hitl_status"] == decision
            assert resp.json()["hitl_decided_by"] == SECOND_ADMIN["sub"]
            assert resp.json()["hitl_decided_at"]

        events = (await db_session.execute(select(TaskEvent))).scalars().all()
        assert {(e.event_type, e.org_id) for e in events} == {
            ("schedule.created", "org-a"),
            ("schedule.approved", "org-a"),
            ("schedule.denied", "org-a"),
        }

    @pytest.mark.parametrize("stop", ["deny", "cancel"])
    async def test_stopping_a_schedule_stops_its_queued_posts(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession, stop: str
    ) -> None:
        schedule_id = await _create(api, as_user)
        queued = {
            "from this schedule": (schedule_id, "pending"),
            "being sent": (schedule_id, "in_flight"),
            "already sent": (schedule_id, "completed"),
            "from another schedule": ("other", "pending"),
        }
        for label, (source, state) in queued.items():
            db_session.add(
                ScheduledActionRow(
                    action_type="social_post",
                    scheduled_for=datetime.now(UTC),
                    status=state,
                    hitl_status="approved",
                    persona_id=label,
                    org_id="org-a",
                    payload={"platform": "bluesky", "materialized_from_schedule": source},
                )
            )
        await db_session.commit()

        if stop == "deny":
            resp = await api.patch(
                f"{SCHEDULES}{schedule_id}/hitl", json={"decision": "denied"}
            )
            assert resp.status_code == 200, resp.text
        else:
            assert (await api.delete(f"{SCHEDULES}{schedule_id}")).status_code == 204
            assert (await db_session.execute(select(Schedule))).first() is None

        db_session.expire_all()
        rows = (await db_session.execute(select(ScheduledActionRow))).scalars().all()
        assert {r.persona_id: (r.status, r.hitl_status) for r in rows} == {
            "from this schedule": ("failed", "denied"),
            "being sent": ("in_flight", "denied"),
            "already sent": ("completed", "approved"),
            "from another schedule": ("pending", "approved"),
        }

    async def test_a_platform_administrator_cancels_any_schedule(
        self, api: httpx.AsyncClient, as_user: As
    ) -> None:
        schedule_id = await _create(api, as_user)
        as_user(PLATFORM_ADMIN)
        assert (await api.delete(f"{SCHEDULES}{schedule_id}")).status_code == 204


class TestScheduleBody:
    async def test_the_server_decides_organization_and_approval(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession
    ) -> None:
        as_user(ADMIN)
        payload = {**BODY["payload"], "org_id": "org-b", "playbook_id": "p", "hitl_status": "x"}
        resp = await api.post(SCHEDULES, json={**BODY, "payload": payload})
        assert resp.status_code == 201, resp.text
        row = (await db_session.execute(select(Schedule))).scalar_one()
        assert (row.org_id, row.hitl_status) == ("org-a", "pending")
        assert row.payload == BODY["payload"]

    @pytest.mark.parametrize(
        "cron_expr", ["0 9-17/2 * * *", "0 9 * * MON", "*/15 8-18 * JAN-JUN 1-5"]
    )
    async def test_accepts_ranges_steps_and_names(
        self, api: httpx.AsyncClient, as_user: As, cron_expr: str
    ) -> None:
        as_user(ADMIN)
        resp = await api.post(SCHEDULES, json={**BODY, "cron_expr": cron_expr})
        assert resp.status_code == 201, resp.text
        assert resp.json()["cron_expr"] == cron_expr

    @pytest.mark.parametrize(
        "change",
        [
            {"cron_expr": "a b c d e"},
            {"cron_expr": "0 9 * *"},
            {"cron_expr": "99 * * * *"},
            {"cron_expr": "0,0" + ",0" * 50 + " * * * *"},
            {"action": "acp_initiate"},
            {"action": "skill_refine"},
            {"action": "memory_compact"},
            {"payload": {"text": "no platform"}},
            {"payload": {"platform": "bluesky"}},
        ],
        ids=str,
    )
    async def test_refuses_what_the_worker_cannot_run(
        self,
        api: httpx.AsyncClient,
        as_user: As,
        db_session: AsyncSession,
        change: dict[str, Any],
    ) -> None:
        as_user(ADMIN)
        resp = await api.post(SCHEDULES, json={**BODY, **change})
        assert resp.status_code == 422, resp.text
        assert (await db_session.execute(select(Schedule))).first() is None


class TestOneOffPosts:
    @pytest.mark.parametrize("user", [MEMBER, WORKER, ADMIN], ids=lambda u: u["sub"])
    @pytest.mark.parametrize("extra", [{}, {"playbook_id": "p"}, {"hitl_status": "pending"}])
    async def test_a_new_post_waits_for_approval(
        self, api: httpx.AsyncClient, as_user: As, user: dict[str, Any], extra: dict[str, Any]
    ) -> None:
        as_user(user)
        resp = await api.post(ACTIONS, json=_one_off(**extra))
        assert resp.status_code == 201, resp.text
        assert resp.json()["hitl_status"] == "pending"
        assert resp.json()["org_id"] == "org-a"

    async def test_a_campaign_post_waits_for_approval(
        self, api: httpx.AsyncClient, as_user: As
    ) -> None:
        as_user(MEMBER)
        resp = await api.post(CAMPAIGN, json=_campaign())
        assert resp.status_code == 201, resp.text
        assert [row["hitl_status"] for row in resp.json()["created"]] == ["pending"]

    @pytest.mark.parametrize("platform", ["email", " Email "])
    async def test_email_is_refused_on_every_route(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession, platform: str
    ) -> None:
        email = {"to": "a@example.com", "subject": "s", "body": "b"}
        action = _one_off(payload={**email, "platform": platform})
        campaign = _campaign(platform=platform)
        campaign["posts"][0]["payload"] = email
        as_user(ADMIN)
        direct = [
            await api.post(ACTIONS, json=action),
            await api.post(f"{ACTIONS}batch", json={"actions": [_one_off(), action]}),
            await api.post(SCHEDULES, json={**BODY, "payload": action["payload"]}),
        ]
        campaigns = [
            await api.post(f"{ACTIONS}campaign-social", json=campaign),
            await api.post(CAMPAIGN, json=campaign),
        ]
        assert [r.status_code for r in direct + campaigns] == [422] * 5
        assert all("does not send email" in r.json()["detail"] for r in direct)
        await db_session.rollback()  # the batch's first post was never committed
        for model in (ScheduledActionRow, Schedule):
            assert (await db_session.execute(select(model))).first() is None

    async def test_approval_is_not_part_of_the_request(
        self, api: httpx.AsyncClient, as_user: As, db_session: AsyncSession
    ) -> None:
        as_user(ADMIN)
        single = await api.post(ACTIONS, json=_one_off(hitl_status="approved"))
        batch = await api.post(
            f"{ACTIONS}batch", json={"actions": [_one_off(hitl_status="approved")]}
        )
        campaign = await api.post(CAMPAIGN, json=_campaign(require_hitl=False))
        assert [r.status_code for r in (single, batch, campaign)] == [422] * 3
        assert (await db_session.execute(select(ScheduledActionRow))).first() is None

    @pytest.mark.parametrize("user", [GUEST, DEMO, NO_ORG], ids=["guest", "demo", "no-org"])
    async def test_accounts_outside_an_organization_are_refused(
        self, api: httpx.AsyncClient, as_user: As, user: dict[str, Any]
    ) -> None:
        as_user(user)
        responses = [
            await api.post(ACTIONS, json=_one_off()),
            await api.post(f"{ACTIONS}batch", json={"actions": [_one_off()]}),
            await api.post(f"{ACTIONS}campaign-social", json=_campaign()),
            await api.post(CAMPAIGN, json=_campaign()),
        ]
        assert [r.status_code for r in responses] == [403] * 4

    @pytest.mark.parametrize(
        ("user", "expected"),
        [(ADMIN, 200), (MEMBER, 403), (WORKER, 403), (DEMO, 403), (OTHER_ORG_ADMIN, 404)],
        ids=["admin", "member", "worker", "demo", "other-org-admin"],
    )
    async def test_administrators_of_the_organization_approve(
        self, api: httpx.AsyncClient, as_user: As, user: dict[str, Any], expected: int
    ) -> None:
        as_user(MEMBER)
        action_id = (await api.post(ACTIONS, json=_one_off())).json()["id"]
        as_user(user)
        resp = await api.patch(f"{ACTIONS}{action_id}/hitl", json={"decision": "approved"})
        assert resp.status_code == expected, resp.text
