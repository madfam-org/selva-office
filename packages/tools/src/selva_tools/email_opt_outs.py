"""Opt-outs from marketing email, kept in PhyndCRM's consent API.

Two halves of one promise. ``unsubscribe_url`` signs the link every marketing
email carries, and ``marketing_email_refusal`` asks PhyndCRM, before each send,
whether the person used it. The page behind the link belongs to madfam-site
(``apps/web/lib/unsubscribe.ts``), which reads the same token; both repos test
the same known answer.

Both need ``PHYND_CONSENT_EVENTS_SECRET``, PhyndCRM's own consent key. Without
it, or without an answer from PhyndCRM, marketing email is not sent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)

UNSUBSCRIBE_PAGE = "https://madfam.io/unsubscribe"

_LINK_KEY_LABEL = b"madfam-unsubscribe-link/v1"
_CHECK_PATH = "/api/v1/consent/check"
# PhyndCRM picks the tenant from the host. The in-cluster address names none, so
# say which one: the tenant madfam.io saves opt-outs in.
_CRM_PUBLIC_HOST = "crm.madfam.io"
_ATTEMPTS = 2

_UNAVAILABLE = (
    "Not sent: the opt-out list in PhyndCRM could not be checked. "
    "Marketing email waits until it can be."
)
_BY_STATUS = {
    "revoked": "Not sent: this person withdrew their consent to marketing email.",
    "pending_double_opt_in": "Not sent: this person has not confirmed their subscription yet.",
}


def _secret() -> str:
    """The consent key exactly as provisioned (never trimmed); blank is unset."""
    secret = os.environ.get("PHYND_CONSENT_EVENTS_SECRET", "")
    return secret if secret.strip() else ""


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def unsubscribe_url(email: str) -> str:
    """The signed opt-out link for one address, or the bare page without a key."""
    secret = _secret()
    if not secret:
        return UNSUBSCRIBE_PAGE
    payload = _base64url(email.strip().lower().encode())
    # A derived key, so a link can never pass for a signed request to PhyndCRM.
    key = hmac.new(secret.encode(), _LINK_KEY_LABEL, hashlib.sha256).digest()
    mac = hmac.new(key, payload.encode(), hashlib.sha256).digest()
    return f"{UNSUBSCRIBE_PAGE}?t={payload}.{_base64url(mac)}"


async def _fetch_consent(email: str) -> dict[str, Any] | None:
    """PhyndCRM's answer for one address, or None when there is none to trust."""
    base_url = os.environ.get("PHYND_CRM_URL", "").strip().rstrip("/")
    secret = _secret()
    if not base_url or not secret:
        logger.error("Opt-out check skipped: PHYND_CRM_URL or PHYND_CONSENT_EVENTS_SECRET is unset")
        return None

    body = json.dumps({"identifier": email.strip().lower(), "channel": "email"}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    outcome = ""
    async with httpx.AsyncClient(timeout=5.0) as client:
        for _ in range(_ATTEMPTS):
            try:
                response = await client.post(
                    f"{base_url}{_CHECK_PATH}",
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "x-webhook-signature": signature,
                        "x-webhook-timestamp": datetime.now(UTC).isoformat(),
                        "x-forwarded-host": _CRM_PUBLIC_HOST,
                    },
                )
                if response.status_code == 200:
                    answer = response.json()
                    return answer if isinstance(answer, dict) else None
                outcome = f"status {response.status_code}"
                if response.status_code != 429 and response.status_code < 500:
                    break
            except (httpx.HTTPError, ValueError) as exc:
                outcome = type(exc).__name__
    # Never the address: only what went wrong.
    logger.error("Opt-out check failed: %s", outcome)
    return None


async def marketing_email_refusal(email: str) -> str | None:
    """Why marketing email must not go to ``email``, or None when it may.

    It may go to anyone who has not opted out, including people PhyndCRM has no
    record of (owner's rule, 2026-12-23). An opt-out, a withdrawn consent and an
    unconfirmed sign-up refuse it, and so does any answer that cannot be read.
    """
    answer = await _fetch_consent(email)
    if answer is None:
        return _UNAVAILABLE
    suppressed = answer.get("suppressed")
    status = answer.get("consent_status", "missing")
    if suppressed is True:
        return "Not sent: this person opted out of marketing email."
    if suppressed is not False:
        return _UNAVAILABLE
    if status is None or status == "granted":
        return None
    return _BY_STATUS.get(str(status), _UNAVAILABLE)
