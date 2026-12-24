"""Lightweight service consumption tracking for nexus-api.

Posts to the events API, which files the event and shows it in the live feed.
Fire-and-forget: an event that is not saved leaves a warning and never raises.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def emit_proxy_usage(
    org_id: str,
    caller: str,
    provider: str,
    model: str,
    usage: dict[str, int],
    duration_ms: int,
) -> None:
    """Record an inference proxy call in the activity of ``org_id``, who made it.

    Waits for the answer, up to two seconds: keep it off the event loop.
    """
    try:
        import os

        import httpx

        nexus_url = os.environ.get("NEXUS_API_URL", "http://localhost:4300")
        worker_token = os.environ.get("WORKER_API_TOKEN", "")
        if not worker_token:
            return

        httpx.post(
            f"{nexus_url}/api/v1/events/",
            json={
                "event_type": "service_call",
                "event_category": "inference_proxy",
                "provider": provider,
                "model": model,
                "token_count": usage.get("total_tokens", 0),
                "duration_ms": duration_ms,
                "payload": {
                    "caller": caller,
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                },
            },
            headers={
                "Authorization": f"Bearer {worker_token}",
                "X-Selva-Tenant-Org": org_id,
            },
            timeout=2.0,
        ).raise_for_status()
    except Exception as exc:
        logger.warning("Inference activity event not saved: %s", exc)
