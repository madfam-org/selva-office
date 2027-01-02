"""Synthetic registration, tenant and expiry checks for inference usage."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_api.config import Settings
from nexus_api.models import ComputeTokenLedger
from nexus_api.routers import metrics
from nexus_api.services.metrics_provider_marks import load_registrations

_PROVIDER = "engine-a"
_KEY = "example-labs"
_ORG = "workspace-a"
_FILE = "a" * 64 + ".svg"


@pytest.fixture
def snapshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    now = int(time.time())
    policy = {
        "enabled": True,
        "terms_published": True,
        "org_id": _ORG,
        "registrations": {
            _PROVIDER: {"key": _KEY, "since": now - 600, "name": "Example Labs"},
        },
    }
    data = {
        "scope": "inference-usage",
        "org_id": _ORG,
        "issued_at": now,
        "expires_at": now + 120,
        "marks": {
            _KEY: {
                "key": _KEY,
                "active": True,
                "light": {"file": _FILE, "treatment": "tile"},
                "dark": None,
            },
        },
    }
    path = tmp_path / "artwork.json"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("METRICS_PROVIDER_MARKS_POLICY", json.dumps(policy))
    monkeypatch.setenv("METRICS_PROVIDER_MARKS_FILE", str(path))
    return policy, data, path


@pytest.mark.parametrize(
    "field, value",
    [("enabled", False), ("terms_published", False), ("enabled", "true"), ("org_id", "other")],
)
def test_policy_before_any_read(
    snapshot: tuple[dict[str, Any], dict[str, Any], Path],
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: object,
) -> None:
    policy, _, _ = snapshot
    policy[field] = value
    monkeypatch.setenv("METRICS_PROVIDER_MARKS_POLICY", json.dumps(policy))
    monkeypatch.setattr(Path, "open", lambda *_: pytest.fail("Unexpected file read"))
    assert load_registrations(_ORG) == {}


def test_expired_malformed_or_withdrawn_snapshot(
    snapshot: tuple[dict[str, Any], dict[str, Any], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, data, path = snapshot
    assert load_registrations(_ORG)[_PROVIDER].mark["light"]["file"] == _FILE
    assert not load_registrations("workspace-b")
    invalid = [
        {"org_id": "other"},
        {"scope": "other"},
        {"expires_at": data["issued_at"]},
        {"issued_at": data["issued_at"] + 20},
        {"expires_at": data["issued_at"] + 301},
        {"marks": {_KEY: {"key": "other", "active": True}}},
        {"marks": {_KEY: {"key": _KEY, "active": False}}},
    ]
    for change in invalid:
        path.write_text(json.dumps({**data, **change}))
        assert not load_registrations(_ORG)
    for bad in ("", "{", "[]", '{"key":"one","key":"two"}', "x" * 65537):
        path.write_text(bad)
        assert not load_registrations(_ORG)
    path.unlink()
    assert not load_registrations(_ORG)
    monkeypatch.delenv("METRICS_PROVIDER_MARKS_POLICY")
    assert not load_registrations(_ORG)


@pytest.mark.parametrize(
    "file", [_FILE + "?x", _FILE.upper(), "../" + _FILE, "https://foreign.invalid/" + _FILE]
)
def test_no_remote_or_unverified_file(
    snapshot: tuple[dict[str, Any], dict[str, Any], Path], file: str
) -> None:
    _, data, path = snapshot
    item = data["marks"][_KEY]
    item["light"]["file"] = file
    item["dark"] = {"file": _FILE, "treatment": "bare"}
    path.write_text(json.dumps(data))
    mark = load_registrations(_ORG)[_PROVIDER].mark
    assert mark["light"] is None and mark["dark"] is None
    assert file not in json.dumps(mark)


@pytest.mark.asyncio
async def test_guarded_dashboard(
    db_session: AsyncSession, snapshot: tuple[dict[str, Any], dict[str, Any], Path]
) -> None:
    now = datetime.now(UTC)
    for model, org, caller, age in [
        ("valid", _ORG, "runtime", 60),
        ("foreign", "workspace-b", "runtime", 60),
        ("mixed", _ORG, "runtime", 60),
        ("mixed", _ORG, None, 60),
        ("before", _ORG, "runtime", 700),
    ]:
        db_session.add(
            ComputeTokenLedger(
                org_id=org,
                provider=_PROVIDER,
                model=model,
                caller=caller,
                action="inference_proxy",
                amount=123,
                created_at=now - timedelta(seconds=age),
            )
        )
    await db_session.flush()
    app = FastAPI()
    app.include_router(metrics.router)
    user = {"sub": "viewer", "org_id": _ORG, "org_roles": ["admin"], "roles": []}
    settings = Settings.model_construct(dev_auth_bypass=False)
    app.dependency_overrides[metrics.get_current_user] = lambda: user
    app.dependency_overrides[metrics.get_db] = lambda: db_session
    app.dependency_overrides[metrics.get_settings] = lambda: settings
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://app.invalid"
    ) as client:

        async def rows() -> dict[str, Any]:
            response = await client.get("/dashboard?period=1h")
            assert response.status_code == 200
            assert "no-store" in response.headers["cache-control"]
            return {r["model"]: r for r in response.json()["cost_breakdown"]}

        result = await rows()
        assert set(result) == {"valid", "mixed", "before"}
        assert result["valid"]["provider_mark"]["name"] == "Example Labs"
        assert result["mixed"]["total_tokens"] == 246
        assert "provider_mark" not in result["mixed"]
        assert "provider_mark" not in result["before"]
        for denied in [
            {"sub": ""},
            {"sub": "service:job"},
            {"roles": ["service"]},
            {"org_roles": [], "roles": ["admin"]},
            {"org_id": "workspace-b"},
        ]:
            app.dependency_overrides[metrics.get_current_user] = lambda denied=denied: {
                **user,
                **denied,
            }
            assert all("provider_mark" not in row for row in (await rows()).values())
        app.dependency_overrides[metrics.get_current_user] = lambda: user
        settings.dev_auth_bypass = True
        assert all("provider_mark" not in row for row in (await rows()).values())
