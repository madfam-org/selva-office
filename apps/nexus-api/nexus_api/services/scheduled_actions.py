"""Enqueue and validate scheduled_actions rows (Phase 2.5 producer)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Schedule, ScheduledActionRow
from ..schemas.scheduled_actions import (
    CampaignSocialScheduleRequest,
    ScheduledActionCreate,
    ScheduledActionResponse,
)

logger = logging.getLogger(__name__)

# ``x`` (Twitter) and ``linkedin`` are accepted channels whose post executors
# SHIP DARK (disabled by default via SELVA_X_POST_ENABLED /
# SELVA_LINKEDIN_POST_ENABLED). Enqueue is allowed; the worker fails the row
# closed with a clear error until the operator arms + provisions the channel.
_SUPPORTED_PLATFORMS = frozenset(
    {"mastodon", "bluesky", "reddit", "x", "linkedin", "email"}
)
_DEFAULT_PLAYBOOK_BY_PLATFORM: dict[str, str] = {
    "reddit": "reddit_promo_v1",
    "mastodon": "mastodon_promo_v1",
    "bluesky": "bluesky_promo_v1",
    "x": "x_promo_v1",
    "linkedin": "linkedin_promo_v1",
}


def _validate_social_payload(platform: str, payload: dict[str, Any]) -> None:
    platform = platform.strip().lower()
    if platform not in _SUPPORTED_PLATFORMS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported platform '{platform}'",
        )
    if platform == "mastodon" and not (payload.get("instance") and payload.get("status")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="mastodon posts require payload.instance and payload.status",
        )
    if platform == "bluesky" and not (payload.get("text") or payload.get("status")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="bluesky posts require payload.text or payload.status",
        )
    if platform in ("x", "twitter") and not (
        payload.get("text") or payload.get("status")
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="x posts require payload.text or payload.status",
        )
    if platform == "linkedin" and not (
        payload.get("text") or payload.get("status") or payload.get("body")
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="linkedin posts require payload.text, status, or body",
        )
    if platform == "reddit" and not all(
        payload.get(k) for k in ("subreddit", "title", "body")
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="reddit posts require payload.subreddit, title, and body",
        )
    if platform == "email":
        recipient = payload.get("recipient") or payload.get("to")
        body = payload.get("body") or payload.get("html")
        if not recipient or not payload.get("subject") or not body:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="email posts require recipient/to, subject, and body/html",
            )


def _row_to_response(row: ScheduledActionRow) -> ScheduledActionResponse:
    return ScheduledActionResponse(
        id=str(row.id),
        action_type=row.action_type,
        scheduled_for=row.scheduled_for,
        status=row.status,
        payload=row.payload,
        playbook_id=row.playbook_id,
        hitl_status=row.hitl_status,
        persona_id=row.persona_id,
        org_id=row.org_id,
        retry_count=row.retry_count,
        max_retries=row.max_retries,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _normalize_scheduled_for(when: datetime) -> datetime:
    if when.tzinfo is None:
        return when.replace(tzinfo=UTC)
    return when.astimezone(UTC)


async def enqueue_scheduled_action(
    db: AsyncSession,
    *,
    org_id: str,
    body: ScheduledActionCreate,
) -> ScheduledActionResponse:
    if body.action_type != "social_post":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only action_type=social_post is supported today",
        )

    payload = dict(body.payload)
    platform = str(payload.get("platform") or "").strip().lower()
    if not platform:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="payload.platform is required for social_post actions",
        )
    _validate_social_payload(platform, payload)

    now = datetime.now(UTC)
    row = ScheduledActionRow(
        id=uuid.uuid4(),
        action_type=body.action_type,
        scheduled_for=_normalize_scheduled_for(body.scheduled_for),
        status="pending",
        payload=payload,
        playbook_id=body.playbook_id,
        hitl_status="pending",
        persona_id=body.persona_id,
        org_id=org_id,
        max_retries=body.max_retries,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    logger.info(
        "Enqueued scheduled action id=%s org=%s platform=%s for=%s",
        row.id,
        org_id,
        platform,
        row.scheduled_for.isoformat(),
    )
    return _row_to_response(row)


async def enqueue_campaign_social_schedule(
    db: AsyncSession,
    *,
    org_id: str,
    body: CampaignSocialScheduleRequest,
) -> list[ScheduledActionResponse]:
    playbook_id = body.playbook_id or _DEFAULT_PLAYBOOK_BY_PLATFORM.get(body.platform)
    created: list[ScheduledActionResponse] = []

    for item in body.posts:
        payload = {
            **item.payload,
            "platform": body.platform,
            "sku_key": body.sku_key,
        }
        if body.campaign_id:
            payload["campaign_id"] = body.campaign_id

        response = await enqueue_scheduled_action(
            db,
            org_id=org_id,
            body=ScheduledActionCreate(
                action_type="social_post",
                scheduled_for=item.scheduled_for,
                payload=payload,
                playbook_id=playbook_id,
                persona_id=body.persona_id,
            ),
        )
        created.append(response)

    return created


# Set by the server on the schedule or on the queued post, never by the payload.
_SERVER_SET_KEYS = frozenset(
    {"org_id", "playbook_id", "hitl_status", "materialized_from_schedule"}
)


def prepare_social_post_schedule_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a ``schedules`` row payload for ``SOCIAL_POST``.

    Keeps the post itself, checked by the same rules as
    ``enqueue_scheduled_action``, and drops the keys the server sets.
    """
    post = {key: value for key, value in payload.items() if key not in _SERVER_SET_KEYS}

    platform = str(post.get("platform") or "").strip().lower()
    if not platform:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="payload.platform is required for social_post schedules",
        )
    post["platform"] = platform
    _validate_social_payload(platform, post)

    # The worker copies these two into typed ``scheduled_actions`` columns.
    persona_id = post.get("persona_id")
    if persona_id is not None and not (isinstance(persona_id, str) and len(persona_id) <= 64):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="payload.persona_id must be text of at most 64 characters",
        )
    max_retries = post.get("max_retries")
    if max_retries is not None and not (type(max_retries) is int and 0 <= max_retries <= 10):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="payload.max_retries must be a whole number from 0 to 10",
        )
    return post


async def stop_queued_posts(db: AsyncSession, schedule: Schedule, *, reason: str) -> None:
    """Stop the posts a schedule has queued and the worker has not sent yet.

    A rate-limited or retried post stays queued for later, so denying or
    cancelling the schedule alone would not stop it. A post the worker is
    sending right now keeps its status and loses its approval, so it is not
    tried again if this attempt fails.
    """
    result = await db.execute(
        select(ScheduledActionRow).where(
            ScheduledActionRow.org_id == schedule.org_id,
            ScheduledActionRow.status.in_(("pending", "in_flight")),
            ScheduledActionRow.payload["materialized_from_schedule"].as_string() == schedule.id,
        )
    )
    now = datetime.now(UTC)
    for row in result.scalars():
        row.hitl_status = "denied"
        row.updated_at = now
        if row.status == "pending":
            row.status = "failed"
            row.last_error = reason
            row.completed_at = now


async def list_org_scheduled_actions(
    db: AsyncSession,
    *,
    org_id: str,
    status_filter: str | None = None,
    limit: int = 50,
) -> list[ScheduledActionResponse]:
    query = (
        select(ScheduledActionRow)
        .where(ScheduledActionRow.org_id == org_id)
        .order_by(ScheduledActionRow.scheduled_for.desc())
        .limit(min(limit, 200))
    )
    if status_filter:
        query = query.where(ScheduledActionRow.status == status_filter)
    result = await db.execute(query)
    return [_row_to_response(row) for row in result.scalars().all()]


async def update_scheduled_action_hitl(
    db: AsyncSession,
    *,
    org_id: str,
    action_id: uuid.UUID,
    decision: str,
) -> ScheduledActionResponse:
    result = await db.execute(
        select(ScheduledActionRow).where(
            ScheduledActionRow.id == action_id,
            ScheduledActionRow.org_id == org_id,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled action not found",
        )
    if row.status not in {"pending", "failed"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot update HITL on status={row.status}",
        )

    row.hitl_status = decision
    row.updated_at = datetime.now(UTC)
    if decision == "denied":
        row.status = "failed"
        row.last_error = "HITL denied"
        row.completed_at = datetime.now(UTC)
    await db.flush()
    return _row_to_response(row)
