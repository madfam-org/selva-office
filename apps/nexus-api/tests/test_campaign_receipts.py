"""Campaign-only receipt contracts, with the real scripts and an in-memory store."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
import pytest_asyncio
from fastapi import HTTPException, Request

from nexus_api import campaign_receipts as receipts
from nexus_api.idempotency import _build_redis_key
from nexus_api.routers import campaigns, scheduled_actions
from nexus_api.schemas.scheduled_actions import (
    CampaignSocialScheduleRequest,
    ScheduledActionResponse,
)
from nexus_api.schemas.tulana_campaign import TulanaFeedbackRequest, TulanaFeedbackResponse
from nexus_api.tenant import TenantContext
from selva_redis_pool import RedisPool

pytestmark = pytest.mark.asyncio

_SOCIAL = "/api/v1/campaigns/schedule-social"
_ALTERNATE = "/api/v1/scheduled-actions/campaign-social"
_FEEDBACK = "/api/v1/campaigns/tulana-feedback"
_KEY = "example"
_USER = {"org_id": "example-org", "sub": "example-subject"}
_POST = {"text": "Example", "fields": {"a": 1, "b": False}}
_SCHEDULE: dict[str, Any] = {
    "sku_key": "sample",
    "platform": "bluesky",
    "posts": [
        {"scheduled_for": "2040-01-01T10:00:00Z", "payload": _POST},
        {"scheduled_for": "2040-01-01T11:00:00Z", "payload": {"text": "Second"}},
    ],
}
_SIGNAL: dict[str, Any] = {
    "sku_key": "sample",
    "summary": "Example summary",
    "outcomes": [{"metric": "one", "value": 1}, {"metric": "two", "value": "2"}],
    "evidence_urls": ["first", "second"],
}


def _slot(path):
    return _build_redis_key(_USER["org_id"], "POST", path, _KEY)


def _pending(**kwargs):
    now = datetime(2040, 1, 1, tzinfo=UTC)
    body = kwargs["body"]
    return [
        ScheduledActionResponse(
            id=f"fixture-{i}",
            action_type="social_post",
            scheduled_for=post.scheduled_for,
            status="pending",
            payload={**post.payload, "platform": body.platform, "sku_key": body.sku_key},
            playbook_id="bluesky_promo_v1",
            hitl_status="pending",
            persona_id=None,
            org_id=kwargs["org_id"],
            retry_count=0,
            max_retries=3,
            last_error=None,
            created_at=now,
            updated_at=now,
        )
        for i, post in enumerate(body.posts)
    ]


@pytest_asyncio.fixture
async def harness(monkeypatch):
    store = fakeredis.aioredis.FakeRedis(decode_responses=True)
    pool = RedisPool(url="in-memory")
    monkeypatch.setattr(pool, "_ensure_pool", AsyncMock(return_value=store))
    monkeypatch.setattr(receipts, "get_redis_pool", lambda **_: pool)
    monkeypatch.setattr(receipts, "get_settings", lambda: SimpleNamespace(redis_url=None))
    db = AsyncMock()
    schedule = AsyncMock(side_effect=lambda db, **kw: _pending(**kw))
    feedback = AsyncMock(
        return_value=TulanaFeedbackResponse(status="accepted", message="Example receipt")
    )
    monkeypatch.setattr(campaigns, "enqueue_campaign_social_schedule", schedule)
    monkeypatch.setattr(scheduled_actions, "enqueue_campaign_social_schedule", schedule)
    monkeypatch.setattr(campaigns, "push_tulana_buyer_signal", feedback)

    async def submit(path, *, key=_KEY, user=None, tenant=None, **changes):
        actor = _USER if user is None else user
        request = Request({"type": "http", "method": "POST", "path": path, "headers": []})
        tenant = TenantContext(org_id=tenant or actor.get("org_id") or "default")
        idem = receipts.get_campaign_receipt(request, key, actor)
        if path in (_SOCIAL, _ALTERNATE):
            body = CampaignSocialScheduleRequest.model_validate({**_SCHEDULE, **changes})
            if path == _ALTERNATE:
                submit_posts = scheduled_actions.schedule_campaign_social_posts
                return await submit_posts(body, db, tenant, idem)
            return await campaigns.campaign_schedule_social(body, db, tenant, idem)
        signal = TulanaFeedbackRequest.model_validate({**_SIGNAL, **changes})
        return await campaigns.tulana_campaign_feedback(signal, request, tenant, actor, idem)

    try:
        yield SimpleNamespace(
            store=store, pool=pool, submit=submit, schedule=schedule, feedback=feedback, db=db
        )
    finally:
        await store.aclose()


async def _conflict(call):
    with pytest.raises(HTTPException) as exc:
        await call
    assert exc.value.status_code == 409
    assert "unconfirmed" in exc.value.detail.lower()
    assert "example" not in exc.value.detail.lower()


async def test_stable_exact_receipts_scope_and_expiry(harness):
    h = harness
    schedule = await h.submit(_SOCIAL)
    accepted = await h.submit(_FEEDBACK)
    assert schedule.count == 2 and all(post.hitl_status == "pending" for post in schedule.created)
    assert accepted.status == "accepted" and accepted.tulana_event_id is None
    assert await h.store.dbsize() == 2
    for path in (_SOCIAL, _FEEDBACK):
        slot = _slot(path)
        assert 86_395 <= await h.store.ttl(slot) <= 86_400
        assert await h.store.expire(slot, 60)
        for user in ({**_USER, "sub": "different"}, {"org_id": _USER["org_id"]}, {"sub": "user"}):
            await _conflict(h.submit(path, user=user))
        await _conflict(h.submit(path, tenant="different"))
        await _conflict(h.submit(path, key=" "))
    assert await h.submit(_FEEDBACK) == accepted
    assert "Example summary" not in await h.store.get(_slot(_FEEDBACK))
    first, second = _SCHEDULE["posts"]
    reordered = {**first, "payload": {"fields": {"b": False, "a": 1}, "text": "Example"}}
    assert await h.submit(_SOCIAL, posts=[reordered, second], require_hitl=True) == schedule
    for path in (_SOCIAL, _FEEDBACK):
        assert 0 < await h.store.ttl(_slot(path)) <= 60
    h.schedule.assert_awaited_once()
    h.db.commit.assert_awaited_once()
    h.feedback.assert_awaited_once()
    assert h.feedback.await_args.kwargs["actor_sub"] == _USER["sub"]
    await h.submit(_SOCIAL, user={**_USER, "org_id": "other"})
    assert h.schedule.await_count == 2 and await h.store.dbsize() == 3


async def test_schedule_fields_and_order_are_bound_even_when_projection_is_identical(harness):
    h = harness
    original = await h.submit(_SOCIAL)
    old = await h.store.get(_slot(_SOCIAL))
    first, second = _SCHEDULE["posts"]
    for changed in (
        {"sku_key": "other"},
        {"platform": "linkedin"},
        {"persona_id": "other"},
        {"campaign_id": "other"},
        {"playbook_id": "bluesky_promo_v1"},
        {"posts": [first]},
        {"posts": [second, first]},
        {"posts": [first, {**second, "scheduled_for": "2040-01-01T11:00:00.001Z"}]},
        {"posts": [first, {**second, "payload": {"text": "Edited"}}]},
        {"posts": [{**first, "payload": {**_POST, "fields": {"a": 1, "b": 0}}}, second]},
        {"posts": [{**first, "payload": {**_POST, "platform": "bluesky"}}, second]},
    ):
        await _conflict(h.submit(_SOCIAL, **changed))
    assert await h.store.get(_slot(_SOCIAL)) == old
    assert await h.submit(_SOCIAL) == original
    h.schedule.assert_awaited_once()
    h.db.commit.assert_awaited_once()


async def test_alternate_schedule_keeps_independent_path_receipts(harness):
    h = harness
    primary = await h.submit(_SOCIAL)
    posts = list(reversed(_SCHEDULE["posts"]))
    alternate = await h.submit(_ALTERNATE, posts=posts)
    assert alternate != primary
    slot = _slot(_ALTERNATE)
    assert 86_395 <= await h.store.ttl(slot) <= 86_400
    assert await h.store.expire(slot, 60)
    assert await h.submit(_ALTERNATE, posts=posts) == alternate
    await _conflict(h.submit(_ALTERNATE))
    assert 0 < await h.store.ttl(slot) <= 60
    legacy = alternate.model_dump_json()
    await h.store.set(slot, legacy, ex=60)
    await _conflict(h.submit(_ALTERNATE, posts=posts))
    assert await h.store.get(slot) == legacy
    assert await h.submit(_SOCIAL) == primary
    assert h.schedule.await_count == h.db.commit.await_count == 2


async def test_feedback_fields_and_order_are_bound(harness):
    h = harness
    original = await h.submit(_FEEDBACK)
    old = await h.store.get(_slot(_FEEDBACK))
    first, second = _SIGNAL["outcomes"]
    for changed in (
        {"sku_key": "other"},
        {"summary": "Updated"},
        {"task_id": "other"},
        {"handoff_id": "other"},
        {"campaign_name": "other"},
        {"evidence_urls": ["second", "first"]},
        {"outcomes": [second, first]},
        {"outcomes": [first, {**second, "source": "other"}]},
        {"outcomes": [{**first, "metric": "other"}, second]},
        {"outcomes": [{**first, "value": "1"}, second]},
    ):
        await _conflict(h.submit(_FEEDBACK, **changed))
    assert await h.store.get(_slot(_FEEDBACK)) == old
    assert await h.submit(_FEEDBACK) == original
    h.feedback.assert_awaited_once()


@pytest.mark.parametrize("path", [_SOCIAL, _FEEDBACK])
async def test_old_unreadable_or_crossed_receipts_are_preserved(harness, path):
    h = harness
    result = await h.submit(path)
    slot = _slot(path)
    record = json.loads(await h.store.get(slot))
    crossed = result.model_dump(mode="json")
    if path == _SOCIAL:
        crossed["created"][0]["org_id"] = "other"
    else:
        crossed["tulana_event_id"] = "other"
    for raw in (
        result.model_dump_json(),
        "broken",
        "null",
        "[]",
        "{}",
        json.dumps({**record, "v": 2}, sort_keys=True, separators=(",", ":")),
        json.dumps({**record, "receipt": crossed}, sort_keys=True, separators=(",", ":")),
        json.dumps({"v": 1, "receipt": record["receipt"]}, sort_keys=True, separators=(",", ":")),
    ):
        await h.store.set(slot, raw, ex=60)
        await _conflict(h.submit(path))
        assert await h.store.get(slot) == raw
        assert 0 < await h.store.ttl(slot) <= 60
    assert h.schedule.await_count + h.feedback.await_count == 1


@pytest.mark.parametrize("path", [_SOCIAL, _ALTERNATE, _FEEDBACK])
async def test_two_simultaneous_requests_can_only_start_one_action(harness, path):
    h = harness
    started, release = asyncio.Event(), asyncio.Event()
    operation = h.feedback if path == _FEEDBACK else h.schedule

    async def wait_for_other(*args, **kw):
        assert not started.is_set(), "a second submission began"
        started.set()
        await release.wait()
        return operation.return_value if path == _FEEDBACK else _pending(**kw)

    operation.side_effect = wait_for_other
    first = asyncio.create_task(h.submit(path))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await _conflict(h.submit(path))
        await _conflict(h.submit(path, sku_key="changed"))
    finally:
        release.set()
        receipt = await first
    assert await h.submit(path) == receipt
    operation.assert_awaited_once()


@pytest.mark.parametrize(("path", "code"), [(_SOCIAL, 503), (_FEEDBACK, 502), (_FEEDBACK, 503)])
async def test_uncertain_failure_leaves_a_hold_without_retry(harness, path, code):
    h = harness
    if path == _SOCIAL:
        h.db.commit.side_effect = HTTPException(code, "Unavailable")
    else:
        h.feedback.side_effect = HTTPException(code, "Unconfirmed")
    with pytest.raises(HTTPException) as failure:
        await h.submit(path)
    assert failure.value.status_code == code
    assert 86_395 <= await h.store.ttl(_slot(path)) <= 86_400
    await _conflict(h.submit(path))
    assert h.schedule.await_count + h.feedback.await_count == 1


async def test_known_precommit_refusal_releases_only_its_reservation(harness):
    h = harness
    h.schedule.side_effect = HTTPException(422, "Post needs text")
    with pytest.raises(HTTPException) as exc:
        await h.submit(_SOCIAL)
    assert exc.value.status_code == 422
    assert await h.store.dbsize() == 0
    h.db.commit.assert_not_awaited()
    h.schedule.assert_awaited_once()


@pytest.mark.parametrize("reject", [False, True])
async def test_expired_writer_cannot_replace_or_release_its_successor(harness, reject):
    h = harness

    async def expired(*args, **kw):
        await h.store.set(_slot(_SOCIAL), "successor", ex=60)
        if reject:
            raise HTTPException(422, "Post needs text")
        return _pending(**kw)

    h.schedule.side_effect = expired
    await _conflict(h.submit(_SOCIAL))
    assert await h.store.get(_slot(_SOCIAL)) == "successor"
    h.schedule.assert_awaited_once()


async def test_missing_header_remains_uncached_for_both_routes(harness):
    h = harness
    for path in (_SOCIAL, _FEEDBACK):
        await h.submit(path, key=None)
        await h.submit(path, key=None)
    assert await h.store.dbsize() == 0
    assert h.schedule.await_count == h.feedback.await_count == 2


async def test_storage_unavailable_before_or_after_effect(harness):
    h = harness
    h.pool._ensure_pool.side_effect = OSError("Uncertain read")
    await _conflict(h.submit(_SOCIAL))
    h.schedule.assert_not_awaited()
    h.pool._ensure_pool.side_effect = [h.store, OSError("Uncertain write"), h.store]
    await _conflict(h.submit(_FEEDBACK))
    await _conflict(h.submit(_FEEDBACK))
    h.feedback.assert_awaited_once()


async def test_receipt_copied_to_another_operation_key_or_tenant_cannot_confirm(harness):
    h = harness
    await h.submit(_FEEDBACK)
    raw = await h.store.get(_slot(_FEEDBACK))
    for org, key in (("other", _KEY), (_USER["org_id"], "other")):
        slot = _build_redis_key(org, "POST", _FEEDBACK, key)
        await h.store.set(slot, raw, ex=60)
        await _conflict(h.submit(_FEEDBACK, key=key, user={**_USER, "org_id": org}))
        assert await h.store.get(slot) == raw
    h.feedback.assert_awaited_once()


async def test_interrupted_feedback_stays_unconfirmed(harness):
    h = harness
    h.feedback.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await h.submit(_FEEDBACK)
    await _conflict(h.submit(_FEEDBACK))
    h.feedback.assert_awaited_once()


async def test_no_automatic_action_on_expiry(harness):
    h = harness
    await h.submit(_FEEDBACK)
    await h.store.expire(_slot(_FEEDBACK), 0)
    assert await h.store.dbsize() == 0
    h.feedback.assert_awaited_once()
    await h.submit(_FEEDBACK, summary="New explicit submission")
    assert h.feedback.await_count == 2


async def test_lost_acknowledgement_never_repeats_successful_feedback(harness, monkeypatch):
    h = harness
    execute = h.store.eval
    attempts = 0

    async def drop_reply(*args):
        nonlocal attempts
        attempts += 1
        result = await execute(*args)
        if attempts == 2:  # Redis stored the receipt, then the caller lost the reply.
            raise OSError("Lost reply")
        return result

    monkeypatch.setattr(h.store, "eval", drop_reply)
    await _conflict(h.submit(_FEEDBACK))
    assert attempts == 2
    await _conflict(h.submit(_FEEDBACK, summary="Changed after uncertainty"))
    assert await h.submit(_FEEDBACK) == h.feedback.return_value
    assert attempts == 4
    h.feedback.assert_awaited_once()


@pytest.mark.parametrize(
    ("path", "body", "edit", "status"),
    [
        (_SOCIAL, _SCHEDULE, {"posts": list(reversed(_SCHEDULE["posts"]))}, 201),
        (_ALTERNATE, _SCHEDULE, {"posts": list(reversed(_SCHEDULE["posts"]))}, 201),
        (_FEEDBACK, _SIGNAL, {"summary": "Revised example"}, 200),
    ],
)
async def test_registered_route_checks_the_caller_and_body_before_replay(
    client, auth_headers, monkeypatch, harness, path, body, edit, status
):
    from nexus_api.auth import get_current_user
    from nexus_api.main import app

    actor = {**_USER, "roles": []}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor.copy())
    headers = {**auth_headers, "Idempotency-Key": _KEY}
    first = await client.post(path, json=body, headers=headers)
    assert first.status_code == status
    repeat = await client.post(path, json=body, headers=headers)
    assert repeat.status_code == status
    assert repeat.json() == first.json()

    changed = await client.post(path, json={**body, **edit}, headers=headers)
    assert changed.status_code == 409
    assert "unconfirmed" in changed.json()["detail"].lower()
    assert "receipt" not in changed.json()
    actor["sub"] = "another-reviewer"
    assert (await client.post(path, json=body, headers=headers)).status_code == 409
    actor.update(_USER, roles=["guest"])
    assert (await client.post(path, json=body, headers=headers)).status_code == 403
    actor["roles"] = []
    restored = await client.post(path, json=body, headers=headers)
    assert restored.status_code == status
    assert restored.json() == first.json()
    assert harness.schedule.await_count == int(path in (_SOCIAL, _ALTERNATE))
    assert harness.feedback.await_count == int(path == _FEEDBACK)
