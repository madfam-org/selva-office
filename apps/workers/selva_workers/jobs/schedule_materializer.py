"""Materialize ``schedules`` cron rows into ``scheduled_actions`` due rows.

Bridges the Gap-3 schedules CRUD table (user-defined recurring cron) with
the Phase 2.5 ``scheduled_actions`` queue drained by
``social_post_executor.run()``.

Only approved schedules run. The organization and the approval come from the
schedule's columns, which the API sets; the payload holds only the post. The
queued row carries the schedule's approval, so the executor sends it.

Each schedule is handled in its own savepoint: one that cannot be read or
queued is logged and skipped, and the others still run.

Runs once per minute from the worker main loop — same cadence pattern as
``social_post_executor.periodic_loop``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from selva_workflows.cron import parse_cron

logger = logging.getLogger(__name__)

MATERIALIZER_INTERVAL_SECONDS = 60


def _get_database_url() -> str | None:
    try:
        from selva_workers.config import get_settings

        settings = get_settings()
        if settings.database_url:
            return settings.database_url
    except Exception:
        logger.debug("get_settings() failed in schedule materializer", exc_info=True)
    return os.environ.get("DATABASE_URL")


def _to_psycopg_url(url: str) -> str:
    return url.replace("postgresql+asyncpg", "postgresql")


def cron_matches(dt: datetime, cron_expr: str) -> bool:
    """Whether ``cron_expr`` fires in the minute of ``dt``. Raises ``CronError``."""
    return parse_cron(cron_expr).matches(dt)


def is_schedule_due(cron_expr: str, last_run_at: datetime | None, now: datetime) -> bool:
    """True when cron fires in the current minute and we have not run this minute."""
    minute_bucket = now.replace(second=0, microsecond=0, tzinfo=UTC)
    if not cron_matches(minute_bucket, cron_expr):
        return False
    if last_run_at is None:
        return True
    if last_run_at.tzinfo is None:
        last_run_at = last_run_at.replace(tzinfo=UTC)
    last_bucket = last_run_at.astimezone(UTC).replace(second=0, microsecond=0)
    return last_bucket < minute_bucket


_SELECT_DUE_SCHEDULES_SQL = """
SELECT id, org_id, cron_expr, action, payload, last_run_at
  FROM schedules
 WHERE enabled = true
   AND action = 'social_post'
   AND hitl_status = 'approved'
 FOR UPDATE SKIP LOCKED;
"""

# Columns of the queued row, or facts about it, that a payload never decides.
_SERVER_SET_KEYS = frozenset({"org_id", "playbook_id", "hitl_status", "materialized_from_schedule"})

_INSERT_SCHEDULED_ACTION_SQL = """
INSERT INTO scheduled_actions (
    id, action_type, scheduled_for, status, payload,
    playbook_id, hitl_status, persona_id, org_id,
    retry_count, max_retries, created_at, updated_at
) VALUES (
    %(id)s, %(action_type)s, %(scheduled_for)s, %(status)s, %(payload)s::jsonb,
    %(playbook_id)s, %(hitl_status)s, %(persona_id)s, %(org_id)s,
    %(retry_count)s, %(max_retries)s, NOW(), NOW()
);
"""

_UPDATE_LAST_RUN_SQL = """
UPDATE schedules SET last_run_at = %(last_run_at)s WHERE id = %(id)s;
"""


async def _materialize(conn: Any, row: dict[str, Any], now: datetime) -> bool:
    """Queue one post when the schedule is due. Raises when the row is unusable."""
    if not is_schedule_due(row["cron_expr"], row.get("last_run_at"), now):
        return False

    org_id = str(row.get("org_id") or "").strip()
    if not org_id:
        raise ValueError("no organization")

    stored = row.get("payload") or {}
    payload = dict(json.loads(stored) if isinstance(stored, str) else stored)
    platform = str(payload.get("platform") or "").strip().lower()
    if not platform:
        raise ValueError("payload.platform is missing")

    max_retries = payload.get("max_retries")
    post = {key: value for key, value in payload.items() if key not in _SERVER_SET_KEYS}
    post["materialized_from_schedule"] = str(row["id"])
    post["platform"] = platform

    minute_bucket = now.replace(second=0, microsecond=0, tzinfo=UTC)
    async with conn.cursor() as cur:
        await cur.execute(
            _INSERT_SCHEDULED_ACTION_SQL,
            {
                "id": uuid.uuid4(),
                "action_type": "social_post",
                "scheduled_for": minute_bucket,
                "status": "pending",
                "payload": json.dumps(post),
                "playbook_id": None,
                "hitl_status": "approved",
                "persona_id": payload.get("persona_id"),
                "org_id": org_id,
                "retry_count": 0,
                "max_retries": 3 if max_retries is None else int(max_retries),
            },
        )
        await cur.execute(
            _UPDATE_LAST_RUN_SQL,
            {"id": row["id"], "last_run_at": minute_bucket},
        )
    logger.info(
        "Materialized schedule %s → scheduled_action org=%s platform=%s",
        row["id"],
        org_id,
        platform,
    )
    return True


async def run() -> dict[str, Any]:
    """Materialize due cron schedules into ``scheduled_actions`` rows."""
    summary: dict[str, Any] = {"examined": 0, "materialized": 0, "skipped": 0, "errors": []}

    db_url = _get_database_url()
    if not db_url:
        logger.debug("DATABASE_URL unset — schedule materializer idle")
        return summary

    try:
        from psycopg import AsyncConnection
    except ImportError:
        logger.error("psycopg required for schedule materializer")
        return summary

    now = datetime.now(UTC)
    psycopg_url = _to_psycopg_url(db_url)

    try:
        async with await AsyncConnection.connect(psycopg_url) as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute(_SELECT_DUE_SCHEDULES_SQL)
                rows = await cur.fetchall()
                cols = [d.name for d in cur.description] if cur.description else []

            for record in rows:
                row = dict(zip(cols, record, strict=False))
                summary["examined"] += 1
                try:
                    async with conn.transaction():
                        queued = await _materialize(conn, row, now)
                except Exception as exc:
                    msg = f"schedule {row['id']}: {exc.__class__.__name__}: {exc}"
                    logger.warning("Skipping %s", msg)
                    summary["errors"].append(msg)
                    queued = False
                summary["materialized" if queued else "skipped"] += 1
    except Exception as exc:
        logger.exception("Schedule materializer tick failed")
        summary["errors"].append(f"{exc.__class__.__name__}: {exc}")

    return summary


async def periodic_loop(shutdown: asyncio.Event) -> None:
    """Run materializer every minute until shutdown."""
    while not shutdown.is_set():
        try:
            summary = await run()
            if summary.get("materialized"):
                logger.info(
                    "schedule materializer: examined=%d materialized=%d skipped=%d",
                    summary["examined"],
                    summary["materialized"],
                    summary["skipped"],
                )
        except Exception:
            logger.exception("Schedule materializer periodic loop tick failed")

        try:
            await asyncio.wait_for(shutdown.wait(), timeout=MATERIALIZER_INTERVAL_SECONDS)
        except TimeoutError:
            continue
