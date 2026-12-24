"""Tickets for live connections: who gets one, and that it opens one door once."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis
import fakeredis.aioredis
import httpx
import pytest
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

import nexus_api.realtime_tickets as tickets
import nexus_api.routers.approvals as approvals
import nexus_api.routers.events as events
import nexus_api.routers.realtime as realtime
from nexus_api.auth import get_current_user
from nexus_api.config import Settings
from nexus_api.main import app

_PERSON = {
    "sub": "u-1",
    "org_id": "org-a",
    "roles": ["member"],
    "email": "ada@example.test",
    "is_admin": False,
    "org_roles": [],
}
_HOLDER: tickets.TicketHolder = {"sub": "u-1", "org_id": "org-a", "roles": ["member"], "name": ""}


class _Pool:
    """The shared pool's one method, over an in-memory Redis."""

    def __init__(self, server: fakeredis.FakeServer) -> None:
        self._server = server

    async def execute_with_retry(self, command: str, *args: Any, **kwargs: Any) -> Any:
        # A client per call: the socket tests run their own event loop.
        async with fakeredis.aioredis.FakeRedis(
            server=self._server, decode_responses=True
        ) as redis:
            return await getattr(redis, command)(*args, **kwargs)


@pytest.fixture()
def server() -> Iterator[fakeredis.FakeServer]:
    server = fakeredis.FakeServer()
    with patch.object(tickets, "get_redis_pool", lambda **_: _Pool(server)):
        yield server


@pytest.fixture()
def redis(server: fakeredis.FakeServer) -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(server=server, decode_responses=True)


@pytest.fixture()
async def person(client: httpx.AsyncClient) -> AsyncGenerator[dict[str, Any], None]:
    """Who the API takes the caller for. A test changes it in place."""
    user = {**_PERSON}
    app.dependency_overrides[get_current_user] = lambda: user
    yield user
    app.dependency_overrides.pop(get_current_user, None)


@contextmanager
def _janua(handler: Callable[[httpx.Request], httpx.Response]) -> Iterator[None]:
    """A configured Janua whose user-info endpoint is ``handler``."""
    real = httpx.AsyncClient
    settings = Settings(janua_issuer_url="https://janua.test", _env_file=None)  # type: ignore[call-arg]
    app.dependency_overrides[realtime.get_settings] = lambda: settings
    try:
        with patch.object(
            realtime.httpx,
            "AsyncClient",
            lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
        ):
            yield
    finally:
        app.dependency_overrides.pop(realtime.get_settings, None)


# -- Issuing ------------------------------------------------------------------


async def test_ticket_stands_for_the_verified_caller(
    client: httpx.AsyncClient, person: dict[str, Any], redis: fakeredis.FakeRedis
) -> None:
    resp = await client.post(
        "/api/v1/realtime/tickets",
        json={"channel": "events", "org_id": "org-b", "sub": "someone-else"},
    )
    assert resp.status_code == 201
    ticket = resp.json()["ticket"]
    assert resp.json()["expires_in"] == tickets.TICKET_TTL_SECONDS

    key = tickets.ticket_key("events", ticket)
    assert redis.keys() == [key]
    assert ticket not in key  # Redis never holds the ticket itself
    assert 0 < redis.ttl(key) <= tickets.TICKET_TTL_SECONDS
    assert json.loads(redis.get(key)) == _HOLDER


async def test_tickets_stay_out_of_the_audit_trail(
    client: httpx.AsyncClient, person: dict[str, Any], server: fakeredis.FakeServer
) -> None:
    """Every page load asks for three; they would bury what people did."""
    with patch("nexus_api.middleware.audit._insert_audit_log", new=AsyncMock()) as audited:
        resp = await client.post("/api/v1/realtime/tickets", json={"channel": "events"})
    assert resp.status_code == 201
    audited.assert_not_called()


async def test_unknown_channel_is_refused(
    client: httpx.AsyncClient, person: dict[str, Any], redis: fakeredis.FakeRedis
) -> None:
    resp = await client.post("/api/v1/realtime/tickets", json={"channel": "admin"})
    assert resp.status_code == 422
    assert redis.keys() == []


async def test_service_credential_gets_no_ticket(
    client: httpx.AsyncClient, person: dict[str, Any], redis: fakeredis.FakeRedis
) -> None:
    person.update(sub="service:worker", roles=["service", "worker"])
    resp = await client.post("/api/v1/realtime/tickets", json={"channel": "events"})
    assert resp.status_code == 403
    assert redis.keys() == []


async def test_without_redis_no_ticket(client: httpx.AsyncClient, person: dict[str, Any]) -> None:
    broken = AsyncMock()
    broken.execute_with_retry.side_effect = ConnectionError("no redis")
    with patch.object(tickets, "get_redis_pool", lambda **_: broken):
        resp = await client.post("/api/v1/realtime/tickets", json={"channel": "events"})
        assert resp.status_code == 503
        assert await tickets.redeem_ticket("events", "anything") is None


@pytest.mark.parametrize(
    ("answer", "name"),
    [
        (httpx.Response(200, json={"sub": "u-1", "name": " Ada Lovelace "}), "Ada Lovelace"),
        (httpx.Response(200, json={"sub": "u-1", "name": None}), "ada"),
        (httpx.Response(200, json={"sub": "u-1", "name": "x" * 200}), "x" * 80),
        (httpx.Response(200, text="<html>"), "ada"),
        (httpx.Response(503), "ada"),
    ],
)
async def test_office_ticket_names_the_person(
    client: httpx.AsyncClient,
    person: dict[str, Any],
    redis: fakeredis.FakeRedis,
    answer: httpx.Response,
    name: str,
) -> None:
    asked: list[httpx.Request] = []

    def janua(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answer

    with _janua(janua):
        resp = await client.post(
            "/api/v1/realtime/tickets",
            json={"channel": "office"},
            headers={"Authorization": "Bearer the-session"},
        )
    assert resp.status_code == 201
    assert str(asked[0].url) == "https://janua.test/api/v1/oauth/userinfo"
    assert asked[0].headers["authorization"] == "Bearer the-session"
    stored = redis.get(tickets.ticket_key("office", resp.json()["ticket"]))
    assert json.loads(stored)["name"] == name


# -- Redeeming ----------------------------------------------------------------


async def test_ticket_works_once_and_on_its_channel_only(server: fakeredis.FakeServer) -> None:
    ticket = await tickets.issue_ticket("approvals", _HOLDER)
    assert await tickets.redeem_ticket("events", ticket) is None
    assert await tickets.redeem_ticket("approvals", ticket) == _HOLDER
    assert await tickets.redeem_ticket("approvals", ticket) is None


async def test_lapsed_ticket_is_refused(
    server: fakeredis.FakeServer, redis: fakeredis.FakeRedis
) -> None:
    ticket = await tickets.issue_ticket("approvals", _HOLDER)
    redis.pexpire(tickets.ticket_key("approvals", ticket), 0)
    assert await tickets.redeem_ticket("approvals", ticket) is None


# -- The two sockets ----------------------------------------------------------

_SOCKETS = [
    ("approvals", approvals, "manager", "approval_batch"),
    ("events", events, "event_manager", "event_batch"),
]


@pytest.fixture(params=_SOCKETS, ids=[s[0] for s in _SOCKETS])
def socket(request: pytest.FixtureRequest) -> Iterator[tuple[str, Any, str]]:
    """A socket as deployed: no development bypass, so only its own check opens it."""
    channel, module, manager, batch = request.param
    production_like = Settings(
        database_url="sqlite+aiosqlite://",
        environment="development",
        dev_auth_bypass=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    with patch.object(module, "get_settings", lambda: production_like):
        yield channel, getattr(module, manager), batch


async def _issue(channel: Any, **changes: Any) -> str:
    return await tickets.issue_ticket(channel, {**_HOLDER, **changes})  # type: ignore[typeddict-item]


def _settle(ws: WebSocketTestSession, batch: str) -> None:
    """Receive the first batch and wait until the server is done with the database.

    Leaving earlier cancels the server inside its session, which the in-memory
    database never recovers from.
    """
    assert ws.receive_json()["type"] == batch
    ws.send_text("ping")
    assert ws.receive_json()["type"] == "pong"


def _refused(url: str) -> bool:
    with pytest.raises(WebSocketDisconnect) as closed, TestClient(app).websocket_connect(url):
        pass
    return closed.value.code == 4401


async def test_socket_opens_once_for_the_holders_organization(
    server: fakeredis.FakeServer, socket: tuple[str, Any, str], db_session: Any
) -> None:
    channel, manager, batch = socket
    ticket = await _issue(channel)
    # A client cannot pick another organization next to a ticket.
    url = f"/api/v1/{channel}/ws?ticket={ticket}&org_id=org-b"
    with (
        patch.object(manager, "connect", wraps=manager.connect) as connect,
        TestClient(app).websocket_connect(url) as ws,
    ):
        _settle(ws, batch)
    assert connect.await_args.kwargs["org_id"] == "org-a"
    assert connect.await_args.args[1].startswith("u-1-")
    assert _refused(url)


async def test_socket_refuses_other_tickets(
    server: fakeredis.FakeServer, socket: tuple[str, Any, str]
) -> None:
    channel, _, _ = socket
    other = "events" if channel == "approvals" else "approvals"
    assert _refused(f"/api/v1/{channel}/ws?ticket=made-up")
    assert _refused(f"/api/v1/{channel}/ws?ticket={await _issue(other)}")
    assert _refused(f"/api/v1/{channel}/ws?ticket={await _issue('office')}")
    # A ticket is not a token, nor does a bad ticket fall back to one.
    assert _refused(f"/api/v1/{channel}/ws?token={await _issue(channel)}")


async def test_person_without_an_organization_matches_the_rest_routes(
    server: fakeredis.FakeServer, socket: tuple[str, Any, str], db_session: Any
) -> None:
    channel, manager, batch = socket
    ticket = await _issue(channel, org_id=None)
    with (
        patch.object(manager, "connect", wraps=manager.connect) as connect,
        TestClient(app).websocket_connect(f"/api/v1/{channel}/ws?ticket={ticket}") as ws,
    ):
        _settle(ws, batch)
    assert connect.await_args.kwargs["org_id"] == "default"
