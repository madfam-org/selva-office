"""Queue a saved task for the workers without losing it when Redis is down.

The message goes into ``swarm_task_outbox`` in the transaction that saves the
task, then to the Redis stream. When Redis refuses it the row stays
``retryable`` and the worker's publish loop sends it later. A task saved with
no outbox row is never picked up: that is how a task-board card stays a card.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from selva_permissions import resolve_audience
from selva_redis_pool import get_redis_pool

from ..config import get_settings
from ..models import SwarmTask, SwarmTaskOutbox

logger = logging.getLogger(__name__)

_STREAM = "selva:task-stream"

# Existing fixed worker graphs exposed by ordinary dispatch.
FIXED_DISPATCH_GRAPHS = (
    "coding",
    "research",
    "crm",
    "deployment",
    "puppeteer",
    "meeting",
    "billing",
    "accounting",
    "sales",
    "intelligence",
    "operations",
    "campaign",
    "calibration",
)
# This host's opt-in, shared external account has no caller-specific
# spending authority for child jobs. Keep only its tested single task.
A2A_GRAPHS = ("research",)


async def enqueue_task(
    db: AsyncSession,
    task: SwarmTask,
    *,
    source: str,
    required_skills: Sequence[str] = (),
    request_id: str | None = None,
) -> bool:
    """Save ``task`` with its message and publish it. The caller commits.

    Returns whether the message was published now. When it was not, the task is
    ``pending`` until the worker publishes it.
    """
    # This envelope cannot carry a top-level custom workflow.
    external = task.org_id == "a2a-external"
    if external != (source == "a2a"):
        raise ValueError("Invalid external graph_type scope")
    kinds = A2A_GRAPHS if external else FIXED_DISPATCH_GRAPHS
    if task.graph_type not in kinds:
        raise ValueError("Unsupported graph_type for outbox delivery")
    db.add(task)
    await db.flush()
    message: dict[str, Any] = {
        "schema": "selva.task-envelope/v1",
        "task_id": str(task.id),
        "org_id": task.org_id,
        "audience": resolve_audience(task.org_id).value,
        "graph_type": task.graph_type,
        "idempotency_key": str(task.id),
        "source": source,
        "description": task.description,
        "assigned_agent_ids": task.assigned_agent_ids or [],
        "required_skills": list(required_skills),
        "payload": task.payload or {},
        "request_id": request_id,
    }
    outbox = SwarmTaskOutbox(
        task_id=task.id, org_id=task.org_id, stream_name=_STREAM, payload=message
    )
    db.add(outbox)
    await db.flush()

    try:
        pool = get_redis_pool(url=get_settings().redis_url)
        msg_id = str(
            await pool.execute_with_retry("xadd", _STREAM, {"data": json.dumps(message)})
        )
    except Exception as exc:
        task.status = "pending"
        outbox.status = "retryable"
        outbox.retry_count = 1
        outbox.last_error = str(exc)[:2000]
        await db.flush()
        logger.warning("Redis unavailable; task %s will be published later", task.id)
        return False

    task.status = "queued"
    task.stream_message_id = outbox.stream_message_id = msg_id
    outbox.status = "sent"
    outbox.sent_at = datetime.now(UTC)
    await db.flush()
    return True
