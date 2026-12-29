"""CRM dispatch and review must agree on the exact email destination."""

from __future__ import annotations

import re
from collections.abc import Mapping
from email.errors import HeaderParseError
from email.headerregistry import Address


def crm_recipient(state: Mapping[str, object]) -> str | None:
    """Only accept the single explicit address that the reviewer will see."""
    address = state.get("recipient")
    alternate = state.get("contact_email")
    name = state.get("contact_name")
    if state.get("crm_action", "email") != "email":
        return None
    if name is not None and (not isinstance(name, str) or (name and not name.isprintable())):
        return None
    if not isinstance(address, str) or alternate not in (None, "", address):
        return None
    if address.casefold() == "unknown@example.com" or len(address) > 254:
        return None
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", address):
        return None
    try:
        parsed = Address(addr_spec=address)
    except (ValueError, HeaderParseError, IndexError):
        return None
    labels = parsed.domain.split(".")
    if (
        parsed.addr_spec != address
        or len(parsed.username) > 64
        or not all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in labels
        )
    ):
        return None
    return address
