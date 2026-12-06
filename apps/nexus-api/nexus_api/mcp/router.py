"""``POST /mcp``: the HTTP edge of Selva's native MCP (RFC 0051 Phase A).

Order of checks, all before any tool runs:

1. Switch off or no valid ``SELVA_MCP_READ_CLIENT`` binding → 404.
2. A browser ``Origin`` header → 403 (MCP's DNS-rebinding rule; machine
   clients send none).
3. ``auth.verify_jwt``, the same Janua decode as every route (RS256 / JWKS,
   issuer, Selva's API audience ``JANUA_CLIENT_ID``, ``exp``) → 401. The worker
   shared secret is not a JWT and is refused here too.
4. Missing canonical machine identity or ``selva-cogs:read`` → 403.
5. A client or signed organization outside the approved binding → 403.
6. Per-client rate limit (``SELVA_MCP_RATE_PER_MINUTE``) → 429.

Each ``tools/call`` (and each refused-by-rate call) writes ONE audit line on
logger ``selva.mcp.audit``: client, tool, outcome, latency and the SHA-256 of
the canonical arguments. Never the arguments, the org or any result.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response

from ..auth import verify_jwt
from ..config import get_settings
from . import protocol
from .registry import ToolContext
from .tools import TOOLS

audit_logger = logging.getLogger("selva.mcp.audit")

#: Janua machine scope for Selva's COGS reads (RFC 0051 M2: one colon).
SELVA_COGS_READ_SCOPE = "selva-cogs:read"
#: Janua ``client_credentials`` subject prefix.
SERVICE_ACCOUNT_SUB_PREFIX = "service-account:"

try:
    from prometheus_client import Counter

    TOOL_CALLS: Any = Counter(
        "selva_mcp_tool_calls_total",
        "MCP tool calls by tool and outcome (ok, tool_error, invalid_arguments, "
        "unknown_tool, internal_error, rate_limited).",
        ["tool", "outcome"],
    )
except ImportError:  # pragma: no cover - prometheus_client ships with the instrumentator
    TOOL_CALLS = None

router = APIRouter(tags=["mcp"])


class ClientRateLimiter:
    """Fixed one-minute window per machine client, in this process.

    Per pod: with N replicas a client gets up to N x the limit. A shared
    (Redis) counter is a follow-up; the IP-level ``RateLimitMiddleware`` still
    applies in front of this.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[int, int]] = {}

    def allow(self, client: str, limit: int, now: float | None = None) -> bool:
        window = int((time.time() if now is None else now) // 60)
        with self._lock:
            if len(self._windows) > 10_000:  # bounded memory; stale windows only
                self._windows = {k: v for k, v in self._windows.items() if v[0] == window}
            seen_window, count = self._windows.get(client, (window, 0))
            count = count + 1 if seen_window == window else 1
            self._windows[client] = (window, count)
            return count <= limit

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


rate_limiter = ClientRateLimiter()


def audit(client: str, tool: str, outcome: str, latency_ms: int, digest: str = "") -> None:
    if TOOL_CALLS is not None:
        TOOL_CALLS.labels(tool or "-", outcome).inc()
    line = {
        "client": client,
        "tool": tool or "-",
        "outcome": outcome,
        "latency_ms": latency_ms,
        "args_sha256": digest,
    }
    audit_logger.info("mcp.call %s", json.dumps(line, sort_keys=True))


def _require_reader() -> ToolContext:
    settings = get_settings()
    if not settings.selva_mcp_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    client_id, _, org_id = settings.selva_mcp_read_client.partition("@")
    try:
        canonical_org = str(UUID(org_id))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found") from None
    if not re.fullmatch(r"[A-Za-z0-9_-]+", client_id) or org_id != canonical_org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return ToolContext(org_id=org_id, client_id=client_id)


async def _verify_reader(request: Request, reader: ToolContext) -> None:
    """Verify Janua's machine claims and the fixed client and organization."""
    authorization = request.headers.get("authorization", "")
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    settings = get_settings()
    payload = await verify_jwt(token, settings)
    client_id = payload.get("client_id")
    if (
        not isinstance(client_id, str)
        or not client_id
        or payload.get("sub") != f"{SERVICE_ACCOUNT_SUB_PREFIX}{client_id}"
        or payload.get("aud") != settings.janua_client_id
        or payload.get("token_use") != "client_credentials"
        or payload.get("actor_type") != "service_account"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Selva's MCP takes Janua machine tokens only for now (RFC 0051).",
        )
    scope = payload.get("scope")
    if not isinstance(scope, str) or SELVA_COGS_READ_SCOPE not in scope.split():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Service token missing required scope '{SELVA_COGS_READ_SCOPE}'.",
        )
    if (
        client_id != reader.client_id
        or payload.get("org_id") != reader.org_id
        or payload.get("tenant_id") != reader.org_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Service client is not approved for this organization.",
        )


@router.post("/mcp", include_in_schema=False)
async def mcp_post(request: Request) -> Response:
    context = _require_reader()
    if "origin" in request.headers:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Browser origins are not accepted on this endpoint.",
        )
    await _verify_reader(request, context)
    if not rate_limiter.allow(context.client_id, get_settings().selva_mcp_rate_per_minute):
        audit(context.client_id, "", "rate_limited", 0)
        return JSONResponse(
            {"detail": "Rate limit exceeded"}, status_code=429, headers={"Retry-After": "60"}
        )
    version = request.headers.get("mcp-protocol-version", "").strip()
    if version and version not in protocol.SUPPORTED_VERSIONS:
        return JSONResponse(
            {"detail": f"Unsupported MCP-Protocol-Version {version[:32]}"}, status_code=400
        )
    started = time.monotonic()
    exchange = await protocol.handle(await request.body(), context, TOOLS)
    if exchange.method == "tools/call":
        latency_ms = int((time.monotonic() - started) * 1000)
        audit(
            context.client_id,
            exchange.tool,
            exchange.outcome or "invalid_params",
            latency_ms,
            exchange.args_sha256,
        )
    if exchange.body is None:
        return Response(status_code=202)
    return JSONResponse(exchange.body, status_code=exchange.status)


@router.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
async def mcp_other(request: Request) -> Response:
    """Stateless server: no SSE stream to open and no session to end."""
    _require_reader()
    return Response(status_code=405, headers={"Allow": "POST"})
