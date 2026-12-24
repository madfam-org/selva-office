"""Tickets that let a signed-in browser open its live connections."""

from __future__ import annotations

import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from ..auth import get_current_user
from ..config import Settings, get_settings
from ..realtime_tickets import TICKET_TTL_SECONDS, RealtimeChannel, issue_ticket

logger = logging.getLogger(__name__)

router = APIRouter(tags=["realtime"])

# Janua answers in well under a second; a join must not hang on it.
_USERINFO_TIMEOUT_S = 3.0
_MAX_NAME_LENGTH = 80


class RealtimeTicketRequest(BaseModel):
    """The connection the ticket is for."""

    channel: RealtimeChannel


class RealtimeTicketResponse(BaseModel):
    """A ticket for one connection."""

    ticket: str
    expires_in: int


async def _display_name(request: Request, user: dict[str, Any], settings: Settings) -> str:
    """The name others in the office see.

    Janua's access tokens carry no name, so it comes from the user-info endpoint.
    When that has none or does not answer, the part of the email before the @.
    """
    name: str | None = None
    try:
        async with httpx.AsyncClient(timeout=_USERINFO_TIMEOUT_S) as client:
            response = await client.get(
                f"{settings.janua_issuer_url.rstrip('/')}/api/v1/oauth/userinfo",
                headers={"Authorization": request.headers.get("authorization", "")},
            )
            response.raise_for_status()
            name = response.json().get("name")
    except (httpx.HTTPError, ValueError, AttributeError):
        logger.warning("Janua user info unavailable; naming the player from the email")
    if not isinstance(name, str) or not name.strip():
        name = (user.get("email") or "").partition("@")[0]
    return name.strip()[:_MAX_NAME_LENGTH] or "Player"


@router.post("/tickets", status_code=status.HTTP_201_CREATED)
async def create_realtime_ticket(
    body: RealtimeTicketRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> RealtimeTicketResponse:
    """Issue a single-use ticket for one live connection of the caller.

    The ticket carries the caller's verified identity, so the connection sees the
    caller's own organization and nothing else.
    """
    if "service" in user["roles"] or not user.get("sub"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Tickets are for signed-in people.")

    name = await _display_name(request, user, settings) if body.channel == "office" else ""
    try:
        ticket = await issue_ticket(
            body.channel,
            {
                "sub": user["sub"],
                "org_id": user.get("org_id"),
                "roles": user["roles"],
                "name": name,
            },
        )
    except Exception as exc:
        logger.warning("Could not store a realtime ticket", exc_info=True)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live connections are unavailable. Try again in a moment.",
        ) from exc
    return RealtimeTicketResponse(ticket=ticket, expires_in=TICKET_TTL_SECONDS)
