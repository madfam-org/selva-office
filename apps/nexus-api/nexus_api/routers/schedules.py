"""
Schedules router — recurring social posts.

Organization administrators create, approve, list and cancel the schedules of
their own organization. A schedule starts ``pending`` and is approved once;
after that the worker's ``schedule_materializer`` queues a post each time it is
due. There is no edit route: to change a schedule, cancel it and create another,
which needs its own approval.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from selva_workflows.cron import parse_cron

from ..auth import CurrentUser, is_platform_admin, require_org_admin, require_org_caller
from ..database import get_db
from ..models import Schedule, ScheduledAction
from ..schemas.scheduled_actions import ScheduledActionHitlUpdate
from ..services.scheduled_actions import prepare_social_post_schedule_payload, stop_queued_posts

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/schedules", tags=["Schedules"], dependencies=[Depends(require_org_caller)]
)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ScheduleCreate(BaseModel):
    # `example=` was a pydantic-v1 Field kwarg; v2 surfaces the same value
    # via `json_schema_extra` so the OpenAPI doc still carries the sample
    # crontab.
    cron_expr: str = Field(
        ...,
        max_length=100,
        description=(
            "Standard 5-field crontab expression, in UTC. Ranges, steps, lists and "
            "English month and weekday names are accepted (`0 9-17/2 * * MON-FRI`)."
        ),
        json_schema_extra={"example": "0 9 * * 1"},
    )
    # The only action the worker runs.
    action: Literal["social_post"]
    payload: dict[str, Any] = Field(default_factory=dict)
    description: str | None = None

    @field_validator("cron_expr")
    @classmethod
    def _cron_runs_in_the_worker(cls, value: str) -> str:
        parse_cron(value)
        return value


class ScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    org_id: str
    cron_expr: str
    action: ScheduledAction
    payload: dict[str, Any]
    enabled: bool
    description: str | None
    hitl_status: str
    hitl_decided_by: str | None
    hitl_decided_at: str | None
    created_at: str
    last_run_at: str | None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    body: ScheduleCreate,
    user: CurrentUser = Depends(require_org_admin),
    db: AsyncSession = Depends(get_db),
) -> ScheduleResponse:
    """Create a recurring schedule. It runs once an administrator approves it."""
    schedule = Schedule(
        user_id=user["sub"],
        org_id=user["org_id"],
        cron_expr=body.cron_expr,
        action=ScheduledAction(body.action),
        payload=prepare_social_post_schedule_payload(body.payload),
        description=body.description,
        hitl_status="pending",
    )
    db.add(schedule)
    await db.flush()
    await _emit(db, "schedule.created", schedule, user)
    await db.commit()
    logger.info(
        "Schedule %s created by user %s: %s @ %s",
        schedule.id,
        user["sub"],
        schedule.action,
        schedule.cron_expr,
    )
    return _to_response(schedule)


@router.get("/", response_model=list[ScheduleResponse])
async def list_schedules(
    user: CurrentUser = Depends(require_org_admin),
    db: AsyncSession = Depends(get_db),
) -> list[ScheduleResponse]:
    """Return the schedules of the caller's organization, newest first."""
    result = await db.execute(
        select(Schedule)
        .where(Schedule.org_id == user["org_id"])
        .order_by(Schedule.created_at.desc())
    )
    return [_to_response(s) for s in result.scalars().all()]


@router.patch("/{schedule_id}/hitl", response_model=ScheduleResponse)
async def decide_schedule(
    schedule_id: str,
    body: ScheduledActionHitlUpdate,
    user: CurrentUser = Depends(require_org_admin),
    db: AsyncSession = Depends(get_db),
) -> ScheduleResponse:
    """Approve or deny a schedule of the caller's organization.

    One approval covers every later run. Denying an approved schedule stops it,
    along with the posts it has queued and not sent.
    """
    schedule = await db.get(Schedule, schedule_id)
    if schedule is None or schedule.org_id != user["org_id"]:
        raise HTTPException(status_code=404, detail="Schedule not found")

    schedule.hitl_status = body.decision
    schedule.hitl_decided_by = user["sub"]
    schedule.hitl_decided_at = datetime.now(UTC)
    await db.flush()
    if body.decision == "denied":
        await stop_queued_posts(db, schedule, reason="Schedule denied")
    await _emit(db, f"schedule.{body.decision}", schedule, user)
    await db.commit()
    logger.info("Schedule %s %s by %s.", schedule_id, body.decision, user["sub"])
    return _to_response(schedule)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_schedule(
    schedule_id: str,
    user: CurrentUser = Depends(require_org_admin),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Cancel (delete) a schedule, along with the posts it has queued and not sent.

    Administrators cancel any schedule of their organization, whoever created
    it; platform administrators may cancel any.
    """
    schedule = await db.get(Schedule, schedule_id)
    if schedule is None or not (schedule.org_id == user["org_id"] or is_platform_admin(user)):
        raise HTTPException(status_code=404, detail="Schedule not found")

    # Delete first: it waits for a worker tick that holds the row, so the posts
    # that tick queued are visible to the next statement.
    await db.delete(schedule)
    await db.flush()
    await stop_queued_posts(db, schedule, reason="Schedule cancelled")
    await _emit(db, "schedule.deleted", schedule, user)
    await db.commit()
    logger.info("Schedule %s cancelled by %s.", schedule_id, user["sub"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _emit(db: AsyncSession, event_type: str, schedule: Schedule, user: CurrentUser) -> None:
    """Record the change so the office UI activity feed surfaces it.

    Call before the commit: the organization that row-level security checks is
    set for one transaction only. Late import to avoid a circular import with
    the events router.
    """
    from .events import emit_event_db

    await emit_event_db(
        db,
        event_type=event_type,
        event_category="schedule",
        org_id=user["org_id"],
        payload={
            "schedule_id": schedule.id,
            "action": str(schedule.action),
            "cron_expr": schedule.cron_expr,
            "user_sub": user["sub"],
        },
    )


def _to_response(s: Schedule) -> ScheduleResponse:
    return ScheduleResponse(
        id=s.id,
        user_id=s.user_id,
        org_id=s.org_id,
        cron_expr=s.cron_expr,
        action=s.action,
        payload=s.payload,
        enabled=s.enabled,
        description=s.description,
        hitl_status=s.hitl_status,
        hitl_decided_by=s.hitl_decided_by,
        hitl_decided_at=s.hitl_decided_at.isoformat() if s.hitl_decided_at else None,
        created_at=s.created_at.isoformat() if s.created_at else "",
        last_run_at=s.last_run_at.isoformat() if s.last_run_at else None,
    )
