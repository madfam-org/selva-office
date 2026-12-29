"""Bind only keyed campaign scheduling and feedback to their original successful receipt.

A pending slot is a hold, never a successful receipt. Leave it in place on an
uncertain commit, remote result or interrupted request. Only a confirmed
pre-commit validation refusal can relinquish its own reservation.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, TypeVar

from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from selva_redis_pool import RedisPool, get_redis_pool

from .auth import get_current_user
from .config import get_settings
from .idempotency import _DEFAULT_TTL_SECONDS, _build_redis_key

_Response = TypeVar("_Response", bound=BaseModel)

# A single key and atomic operations keep concurrent requests on separate
# replicas from both seeing a miss. A hit never moves the original expiry.
_CLAIM = """
local prior = redis.call('GET', KEYS[1])
if prior then return prior end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""
# A delayed writer must never overwrite or remove a newer claim after expiry.
_FINISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == '' then return redis.call('DEL', KEYS[1]) end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1
"""


def _conflict() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Request unconfirmed. Check Scheduled Posts or Tulana before acting again.",
    )


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


@dataclass(repr=False)
class CampaignReceipt:
    """Request-scoped. A missing header keeps the original uncached path."""

    slot: str | None
    org_id: str | None = None
    subject: str | None = None
    _pool: RedisPool | None = field(default=None, init=False)
    _binding: str = field(default="", init=False)
    _owner: str = field(default="", init=False)

    def _record(self, response: BaseModel) -> str:
        # Store the same response as before, plus a versioned comparison value.
        # Include the result so a crossed response cannot pass on request data alone.
        data = response.model_dump(mode="json")
        return _canonical({"v": 1, "binding": _digest([self._binding, data]), "receipt": data})

    async def begin(
        self, org_id: str, body: BaseModel, response_type: type[_Response]
    ) -> _Response | None:
        if self.slot is None:
            return None
        if org_id != self.org_id or self._owner:
            raise _conflict()
        try:
            self._binding = _digest([self.slot, org_id, self.subject, body.model_dump(mode="json")])
            self._pool = get_redis_pool(url=get_settings().redis_url)
            marker = _canonical({"pending": uuid.uuid4().hex})
            prior = await self._pool.execute_with_retry(
                "eval", _CLAIM, 1, self.slot, marker, _DEFAULT_TTL_SECONDS, max_retries=0
            )
            if type(prior) is int and prior == 1:
                self._owner = marker
                return None
            if isinstance(prior, bytes):
                prior = prior.decode()
            if isinstance(prior, str):
                cached = response_type.model_validate(json.loads(prior)["receipt"])
                if self._record(cached) == prior:
                    return cached
        except Exception:
            # Never echo cache contents, identifiers or parser diagnostics.
            raise _conflict() from None
        raise _conflict()

    async def finish(self, response: BaseModel | None) -> None:
        """Commit a success, or release a known validation refusal with None."""
        if self.slot is None:
            return
        if not self._owner or self._pool is None:
            raise _conflict()
        try:
            result = await self._pool.execute_with_retry(
                "eval",
                _FINISH,
                1,
                self.slot,
                self._owner,
                self._record(response) if response is not None else "",
                _DEFAULT_TTL_SECONDS,
                max_retries=0,
            )
        except Exception:
            raise _conflict() from None
        if type(result) is not int or result != 1:
            raise _conflict()


def get_campaign_receipt(
    request: Request,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
) -> CampaignReceipt:
    if idempotency_key is None:
        return CampaignReceipt(None)
    org_id, subject = user.get("org_id"), user.get("sub")
    if not isinstance(org_id, str) or not org_id.strip():
        raise _conflict()
    if not isinstance(subject, str) or not subject.strip() or not idempotency_key.strip():
        raise _conflict()
    slot = _build_redis_key(org_id, request.method, request.url.path, idempotency_key)
    return CampaignReceipt(slot, org_id, subject)
