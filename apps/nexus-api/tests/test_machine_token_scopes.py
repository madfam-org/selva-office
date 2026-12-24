"""Janua machine tokens: a route takes one only for the scope it names.

Real RS256 tokens signed with a throwaway key go through ``auth.verify_jwt``;
only the JWKS fetch is patched. Synthetic organizations and clients only.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import AsyncGenerator, Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nexus_api import auth as auth_mod
from nexus_api.config import get_settings
from nexus_api.main import app
from nexus_api.models import Agent
from nexus_api.routers import inference_proxy

_ISSUER = "https://janua.test"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = json.loads(RSAAlgorithm.to_jwk(_KEY.public_key())) | {
    "kid": "machine-scope-test",
    "alg": "RS256",
    "use": "sig",
}
_CLIENT = "synthetic-reader"
_ORG = "11111111-1111-4111-8111-111111111111"
_WORKER_TOKEN = "synthetic-worker-token"  # noqa: S105

_AI_TASKS = "/api/v1/convergence/ai-tasks"
_WINDOW = {"period_start": "2026-01-01T00:00:00", "period_end": "2026-02-01T00:00:00"}

#: The inference gateway mounts this router at ``/v1`` (apps/inference-gateway).
_gateway = FastAPI()
_gateway.include_router(inference_proxy.router, prefix="/v1")

#: Every route that takes a machine token, and the scope it asks for.
_MACHINE_ROUTES = {
    ("GET", _AI_TASKS): {"selva:read"},
    ("POST", "/v1/chat/completions"): {"selva:infer"},
    ("POST", "/v1/embeddings"): {"selva:infer"},
}
_ALL_SCOPES = "selva-cogs:read selva:infer selva:read"


def _bearer(**claims: Any) -> dict[str, str]:
    now = int(time.time())
    token = jwt.encode(
        {
            "org_id": _ORG,
            "iss": _ISSUER,
            "aud": get_settings().janua_client_id,
            "iat": now,
            "exp": now + 600,
            **claims,
        },
        _KEY,
        algorithm="RS256",
        headers={"kid": "machine-scope-test"},
    )
    return {"Authorization": f"Bearer {token}"}


def _machine(scope: str) -> dict[str, str]:
    """The claims Janua puts on a ``client_credentials`` token."""
    return _bearer(
        sub=f"service-account:{_CLIENT}",
        client_id=_CLIENT,
        scope=scope,
        token_use="client_credentials",  # noqa: S106
        actor_type="service_account",
        roles=sorted(["service_account", *scope.split()]),
        madfam_org_roles=["service_account"],
        is_admin=False,
        tenant_id=_ORG,
    )


def _person() -> dict[str, str]:
    return _bearer(sub="33333333-3333-4333-8333-333333333333", roles=["member"])


@pytest.fixture(autouse=True)
def _janua(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    settings = get_settings()
    monkeypatch.setattr(settings, "dev_auth_bypass", False)
    monkeypatch.setattr(settings, "janua_issuer_url", _ISSUER)
    monkeypatch.setattr(settings, "worker_api_token", _WORKER_TOKEN)
    with patch.object(auth_mod, "_fetch_jwks", AsyncMock(return_value={"keys": [_JWK]})):
        yield


@pytest.fixture
async def gateway() -> AsyncGenerator[httpx.AsyncClient, None]:
    transport = httpx.ASGITransport(app=_gateway)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def _scopes_asked(dependant: Dependant) -> list[set[str]]:
    """The scopes each use of ``get_current_user`` in a route asks for."""
    asked: list[set[str]] = []
    for dependency in dependant.dependencies:
        if dependency.call is auth_mod.get_current_user:
            asked.append(set(dependency.oauth_scopes or []))
        asked += _scopes_asked(dependency)
    return asked


def _signed_in_routes(application: FastAPI) -> dict[tuple[str, str], list[set[str]]]:
    return {
        (method, route.path): asked
        for route in application.routes
        if isinstance(route, APIRoute) and (asked := _scopes_asked(route.dependant))
        for method in route.methods
    }


def test_only_the_listed_routes_name_a_machine_scope() -> None:
    routes = _signed_in_routes(app) | _signed_in_routes(_gateway)
    named = {key: asked for key, asked in routes.items() if any(asked)}
    # Every use of the dependency in the route has to name the scope.
    assert named == {key: [scopes] for key, scopes in _MACHINE_ROUTES.items()}


async def test_every_other_route_takes_signed_in_accounts_only(client: httpx.AsyncClient) -> None:
    headers = _machine(_ALL_SCOPES)
    answers: dict[tuple[str, str], int] = {}
    for method, path in _signed_in_routes(app).keys() - _MACHINE_ROUTES.keys():
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        body = {} if method not in ("GET", "DELETE") else None
        answers[method, path] = (
            await client.request(method, url, headers=headers, json=body)
        ).status_code

    assert len(answers) > 150
    assert {key: code for key, code in answers.items() if code != 403} == {}


async def test_nothing_is_written_for_a_refused_machine_token(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    body = {"name": "synthetic", "role": "coder"}
    refused = await client.post("/api/v1/agents/", headers=_machine(_ALL_SCOPES), json=body)

    assert refused.status_code == 403
    assert (await db_session.execute(select(func.count()).select_from(Agent))).scalar_one() == 0


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("selva:read", 200),
        (_ALL_SCOPES, 200),
        ("selva:infer", 403),
        ("selva:reader", 403),
        ("", 403),
    ],
)
async def test_convergence_feed_takes_its_scope(
    client: httpx.AsyncClient, scope: str, expected: int
) -> None:
    answer = await client.get(_AI_TASKS, params=_WINDOW, headers=_machine(scope))
    assert answer.status_code == expected


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/chat/completions", {"messages": [{"role": "user", "content": "hola"}]}),
        ("/v1/embeddings", {"input": "hola"}),
    ],
)
async def test_inference_takes_its_scope(
    gateway: httpx.AsyncClient, path: str, body: dict[str, Any]
) -> None:
    # Without X-Sensitivity the route itself answers 400, before any provider.
    admitted = await gateway.post(path, headers=_machine("selva:infer"), json=body)
    refused = await gateway.post(path, headers=_machine("selva:read"), json=body)

    assert (admitted.status_code, refused.status_code) == (400, 403)
    assert "selva:infer" in refused.json()["detail"]


async def test_people_and_the_worker_credential_need_no_scope(
    client: httpx.AsyncClient, gateway: httpx.AsyncClient
) -> None:
    worker = {"Authorization": f"Bearer {_WORKER_TOKEN}", "X-Selva-Tenant-Org": _ORG}
    chat = {"messages": [{"role": "user", "content": "hola"}]}
    for headers in (_person(), worker):
        assert (await client.get("/api/v1/agents/", headers=headers)).status_code == 200
        feed = await client.get(_AI_TASKS, params=_WINDOW, headers=headers)
        assert feed.status_code == 200
        answer = await gateway.post("/v1/chat/completions", headers=headers, json=chat)
        assert answer.status_code == 400  # past sign-in: the missing X-Sensitivity


@pytest.mark.parametrize(
    "mark",
    [
        {"token_use": "client_credentials"},
        {"actor_type": "service_account"},
        {"sub": f"service-account:{_CLIENT}"},
    ],
)
async def test_one_machine_mark_is_enough(client: httpx.AsyncClient, mark: dict[str, str]) -> None:
    headers = _bearer(**{"sub": "synthetic", **mark})
    assert (await client.get("/api/v1/agents/", headers=headers)).status_code == 403


def _close_code(channel: str, headers: dict[str, str]) -> int | None:
    """The code a live channel closes with, or None when it opens.

    An open channel is read to its first answer before leaving: the in-memory
    database does not recover from a server cancelled inside its session.
    """
    token = headers["Authorization"].removeprefix("Bearer ")
    try:
        with TestClient(app).websocket_connect(f"/api/v1/{channel}/ws?token={token}") as live:
            live.receive_json()
            live.send_text("ping")
            assert live.receive_json() == {"type": "pong"}
    except WebSocketDisconnect as closed:
        return closed.code
    return None


@pytest.mark.parametrize("channel", ["approvals", "events"])
def test_live_channels_take_signed_in_accounts_only(channel: str) -> None:
    assert _close_code(channel, _machine(_ALL_SCOPES)) == 4401
    assert _close_code(channel, _person()) is None
