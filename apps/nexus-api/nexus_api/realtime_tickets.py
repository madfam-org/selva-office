"""Single-use tickets for live connections opened by a browser.

A browser cannot send an ``Authorization`` header when it opens a WebSocket, and
the session of a Janua sign-in is an httpOnly cookie no script can read. So the
page asks this API for a ticket over an ordinary authenticated request and
presents the ticket when it connects.

A ticket is random, opens one connection on one channel, and lapses after
``TICKET_TTL_SECONDS``. Redis holds who it belongs to under a hash of the ticket;
redeeming deletes the entry. Without Redis nothing is issued or accepted.

The Colyseus server redeems ``office`` tickets itself, from the same Redis
database (``apps/colyseus/src/auth.ts``): key and value here are that contract.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from typing import Literal, TypedDict

from selva_redis_pool import get_redis_pool

from .config import get_settings

logger = logging.getLogger(__name__)

RealtimeChannel = Literal["approvals", "events", "office"]

TICKET_TTL_SECONDS = 30


class TicketHolder(TypedDict):
    """The verified identity a ticket stands for."""

    sub: str
    org_id: str | None
    roles: list[str]
    name: str


def ticket_key(channel: RealtimeChannel, ticket: str) -> str:
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    return f"selva:realtime-ticket:{channel}:{digest}"


async def issue_ticket(channel: RealtimeChannel, holder: TicketHolder) -> str:
    """Store ``holder`` and return the ticket. Raises when Redis is unavailable."""
    ticket = secrets.token_urlsafe(32)
    pool = get_redis_pool(url=get_settings().redis_url)
    await pool.execute_with_retry(
        "set", ticket_key(channel, ticket), json.dumps(holder), ex=TICKET_TTL_SECONDS
    )
    return ticket


async def redeem_ticket(channel: RealtimeChannel, ticket: str) -> TicketHolder | None:
    """Use up ``ticket`` and return its holder.

    None when it is unknown, used, lapsed or for another channel, and when Redis
    cannot answer.
    """
    try:
        pool = get_redis_pool(url=get_settings().redis_url)
        raw = await pool.execute_with_retry("getdel", ticket_key(channel, ticket))
    except Exception:
        logger.warning("Could not redeem a realtime ticket", exc_info=True)
        return None
    if not isinstance(raw, str | bytes):
        return None
    holder: TicketHolder = json.loads(raw)
    return holder
