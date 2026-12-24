"""Every route asks who is calling, or is listed here with the reason it does not.

A new route without a sign-in dependency fails ``test_no_unlisted_open_route``.
A listed webhook must refuse a stranger while nothing is configured, so an unset
secret can never mean "accept anyone".
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nexus_api.auth import get_current_user
from nexus_api.config import get_settings
from nexus_api.main import app

# Checks other than a signed-in user, by function name.
_OTHER_CHECKS = {"_require_worker_token", "_require_probe_token"}

# Routes that check the caller inside the handler (a signature, a shared secret or
# a token). Each one is called below as a stranger, with nothing configured. The
# chat gateway is mounted twice, at /api/v1/gateway and /api/v1/gateway/gateway.
_CHANNELS = {
    "GET whatsapp/webhook",
    "POST bluebubbles/webhook",
    "POST dingtalk/webhook",
    "POST discord/webhook",
    "POST email/inbound",
    "POST feishu/webhook",
    "POST homeassistant/webhook",
    "POST irc/webhook",
    "POST matrix/webhook",
    "POST mattermost/webhook",
    "POST qq/webhook",
    "POST signal/webhook",
    "POST slack/webhook",
    "POST sms/inbound",
    "POST teams/webhook",
    "POST telegram/webhook",
    "POST webhook/{channel_id}",
    "POST wecom/webhook",
    "POST weixin/webhook",
    "POST whatsapp/webhook",
    "POST yuanbao/webhook",
    "PUT matrix/webhook",
}
_GATEWAY_MOUNTS = ("/api/v1/gateway/", "/api/v1/gateway/gateway/")


def _on_every_mount(channel: str) -> set[str]:
    method, path = channel.split(" ")
    return {f"{method} {mount}{path}" for mount in _GATEWAY_MOUNTS}


_CHECKED_IN_HANDLER = {
    "DELETE /mcp",
    "GET /mcp",
    "POST /mcp",
    "POST /api/v1/billing/webhooks/dhanam",
    "POST /api/v1/gateway/phynd-crm",
    "POST /api/v1/infra/autoheal/alertmanager",
    "POST /api/v1/stripe/webhook",
}.union(*map(_on_every_mount, _CHANNELS))

_SOCKETS = {"WS /api/v1/approvals/ws", "WS /api/v1/events/ws"}

# Routes anyone may read, and why.
_PUBLIC = {
    "GET /health": "liveness for the platform",
    "GET /metrics": "in-cluster scrapes; answers 404 through the public tunnel",
    "GET /api/v1/a2a/.well-known/agent.json": "the A2A agent card is a public document",
    "GET /api/v1/health/consent-ledger-grants": "yes or no on a database rule",
    "GET /api/v1/health/detail": "up or down per dependency",
    "GET /api/v1/health/dlq-stats": "a count; the entries need the worker token",
    "GET /api/v1/health/health": "liveness",
    "GET /api/v1/health/pool-stats": "connection counts",
    "GET /api/v1/health/queue-stats": "queue counts",
    "GET /api/v1/health/ready": "readiness",
    "GET /api/v1/health/rls-status": "row security posture, already in the migrations",
    "GET /api/v1/probe/history": "feeds the public status page",
    "GET /api/v1/probe/latest-run": "feeds the public status page",
}.keys() | _on_every_mount("POST wecom/callback")  # echoes a handshake, starts nothing


def _checks(dependant: Dependant) -> Iterator[object]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _checks(sub)


def _open_routes() -> set[str]:
    found = set()
    for route in app.routes:
        if isinstance(route, APIWebSocketRoute):
            found.add(f"WS {route.path}")
        elif isinstance(route, APIRoute):
            calls = list(_checks(route.dependant))
            if get_current_user in calls or _OTHER_CHECKS & {
                getattr(call, "__name__", "") for call in calls
            }:
                continue
            found |= {f"{method} {route.path}" for method in route.methods}
    return found


def test_no_unlisted_open_route() -> None:
    listed = _CHECKED_IN_HANDLER | _SOCKETS | _PUBLIC
    assert _open_routes() - listed == set(), "add a sign-in dependency, or list the route here"
    assert listed - _open_routes() == set(), "these are closed or gone: take them off the list"


@pytest.mark.parametrize("route", sorted(_CHECKED_IN_HANDLER))
async def test_unconfigured_webhook_refuses_a_stranger(
    client: httpx.AsyncClient, route: str
) -> None:
    method, path = route.split(" ")
    resp = await client.request(
        method,
        path.replace("{channel_id}", "any"),
        params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "x"},
        headers={"Authorization": "Bearer not-a-real-token"},
        json={} if method != "GET" else None,
    )
    assert resp.status_code in {401, 403, 404, 503}, f"{route}: {resp.status_code} {resp.text}"


@pytest.mark.parametrize("route", sorted(_SOCKETS))
def test_socket_refuses_a_stranger(route: str) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        TestClient(app).websocket_connect(route.removeprefix("WS ")),
    ):
        pass
    assert refused.value.code == 4401


async def test_only_a_platform_administrator_starts_a_run(client: httpx.AsyncClient) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "sub": "u-1",
        "org_id": "some-org",
        "roles": [],
        "org_roles": ["admin"],
        "is_admin": False,
    }
    try:
        resp = await client.post(
            "/api/v1/gateway/api/complete",
            headers={"Authorization": "Bearer not-a-real-token"},
            json={"target_url": "https://example.com"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


class TestSignalChannel:
    """The number is only what the caller claims, so the secret decides."""

    _EVENT = {"envelope": {"source": "+15550001", "dataMessage": {"message": "help"}}}

    @pytest.fixture(autouse=True)
    def _configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(get_settings(), "signal_webhook_secret", "relay-secret")
        monkeypatch.setattr(get_settings(), "signal_allowed_numbers", "+15550001")

    async def _send(self, client: httpx.AsyncClient, token: str) -> httpx.Response:
        return await client.post(
            "/api/v1/gateway/signal/webhook",
            headers={"Authorization": f"Bearer {token}"},
            json=self._EVENT,
        )

    async def test_claiming_an_allowed_number_is_not_enough(
        self, client: httpx.AsyncClient
    ) -> None:
        assert (await self._send(client, "guess")).status_code == 401

    async def test_bridge_with_the_secret_is_answered(self, client: httpx.AsyncClient) -> None:
        resp = await self._send(client, "relay-secret")
        assert resp.status_code == 200
        assert resp.json()["action"] == "help"

    async def test_other_numbers_are_refused(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "signal_allowed_numbers", "+15550002")
        assert (await self._send(client, "relay-secret")).status_code == 403

    async def test_empty_allow_list_is_closed(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "signal_allowed_numbers", " , ")
        assert (await self._send(client, "relay-secret")).status_code == 503
