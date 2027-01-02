"""Read short-lived artwork for reviewed inference registrations only."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_BYTES = 64 * 1024
_MAX_AGE = 300
_PROVIDER = re.compile(r"[a-z][a-z0-9_-]{1,49}")
_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,62}[a-z0-9]")
_FILE = re.compile(r"[a-f0-9]{64}\.(?:svg|webp|png)")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def _variant(value: object) -> dict[str, str] | None:
    if not isinstance(value, dict) or set(value) != {"file", "treatment"}:
        return None
    file, treatment = value["file"], value["treatment"]
    if not isinstance(file, str) or not _FILE.fullmatch(file) or treatment not in ("bare", "tile"):
        return None
    return {"file": file, "treatment": treatment}


@dataclass(frozen=True)
class Registration:
    since: int
    mark: dict[str, Any]

    def covers(self, first: datetime, last: datetime) -> bool:
        # The ledger stores UTC. SQLite returns the timestamps without the zone.
        start = first if first.tzinfo else first.replace(tzinfo=UTC)
        end = last if last.tzinfo else last.replace(tzinfo=UTC)
        return self.since <= start.timestamp() <= end.timestamp() <= time.time()


def _parse(policy: dict[str, Any], data: dict[str, Any], org_id: str) -> dict[str, Registration]:
    if data.get("scope") != "inference-usage" or data.get("org_id") != org_id:
        return {}
    issued, expires = data.get("issued_at"), data.get("expires_at")
    if type(issued) is not int or type(expires) is not int:
        return {}
    if not issued <= time.time() < expires <= issued + _MAX_AGE:
        return {}
    approved, items = policy.get("registrations"), data.get("marks")
    if not isinstance(approved, dict) or not isinstance(items, dict):
        return {}
    if len(approved) > 100 or len(items) > 100:
        return {}

    result = {}
    for provider, registration in approved.items():
        if provider in {"unknown", "generic", "local", "other"} or not _PROVIDER.fullmatch(
            provider
        ):
            continue
        if not isinstance(registration, dict):
            continue
        key, name, since = (registration.get(field) for field in ("key", "name", "since"))
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            continue
        if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 100:
            continue
        if type(since) is not int or not 0 < since <= issued:
            continue
        item = items.get(key)
        if not isinstance(item, dict) or item.get("key") != key or item.get("active") is not True:
            continue
        light = _variant(item.get("light"))
        dark = _variant(item.get("dark")) if light else None
        result[provider] = Registration(
            since,
            {
                "provider": provider,
                "name": name.strip(),
                "light": light,
                "dark": dark,
                "expires_at": expires,
            },
        )
    return result


def load_registrations(org_id: str) -> dict[str, Registration]:
    """Read a bounded, replaceable local snapshot. Never fetch a provider or model URL."""
    raw = os.environ.get("METRICS_PROVIDER_MARKS_POLICY", "")
    location = os.environ.get("METRICS_PROVIDER_MARKS_FILE", "")
    if not raw or len(raw) > _MAX_BYTES or not location:
        return {}
    try:
        policy = json.loads(raw, object_pairs_hook=_object)
        if not isinstance(policy, dict) or policy.get("enabled") is not True:
            return {}
        if policy.get("org_id") != org_id or policy.get("terms_published") is not True:
            return {}
        path = Path(location)
        if not path.is_absolute() or not path.is_file():
            return {}
        with path.open("rb") as source:
            contents = source.read(_MAX_BYTES + 1)
        if len(contents) > _MAX_BYTES:
            return {}
        data = json.loads(contents, object_pairs_hook=_object)
        return _parse(policy, data, org_id) if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}
