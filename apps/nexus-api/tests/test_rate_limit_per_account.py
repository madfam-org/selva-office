"""Whose allowance a request uses, in ``RateLimitMiddleware``.

A small app with the real middleware and the real ``get_current_user``. Tokens are
RS256, signed here; only the JWKS HTTP call and the Redis server are stand-ins.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import fakeredis
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from jwt.algorithms import RSAAlgorithm

from nexus_api import auth
from nexus_api.config import Settings, get_settings
from nexus_api.middleware import rate_limit

LIMIT = 3
ISSUER = "https://janua.example.com"
WORKER_SECRET = "worker-secret-for-tests"
OFFICE = "10.0.0.1"  # the office-ui server: every browser arrives from here

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK: dict[str, Any] = {**json.loads(RSAAlgorithm.to_jwk(_KEY.public_key())), "kid": "k1"}

_SETTINGS = Settings(
    environment="development",
    dev_auth_bypass=False,
    janua_issuer_url=ISSUER,
    janua_client_id="selva-office",
    worker_api_token=WORKER_SECRET,
    _env_file=None,  # type: ignore[call-arg]
)


def token(sub: str | None, *, key: Any = _KEY, **claims: Any) -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "org_id": "org-1",
        "roles": [],
        "iss": ISSUER,
        "aud": "selva-office",
        "iat": now,
        "exp": now + 900,
        **claims,
    }
    if sub is None:
        del payload["sub"]
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "k1"})


class Api:
    """The app under test, called from a chosen address."""

    def __init__(self) -> None:
        self.app = FastAPI()
        self.app.add_middleware(
            rate_limit.RateLimitMiddleware, redis_url="redis://test", requests_per_minute=LIMIT
        )
        self.app.dependency_overrides[get_settings] = lambda: _SETTINGS

        @self.app.get("/private", dependencies=[Depends(auth.get_current_user)])
        async def private() -> str:
            return "ok"

    async def get(self, bearer: str | None, address: str = OFFICE) -> int:
        transport = httpx.ASGITransport(app=self.app, client=(address, 50000))
        headers = {"Authorization": f"Bearer {bearer}".encode()} if bearer else {}
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            return (await client.get("/private", headers=headers)).status_code

    async def use_up(self, bearer: str | None, address: str = OFFICE) -> None:
        """Spend a whole allowance and check that the next request is refused."""
        for _ in range(LIMIT):
            assert await self.get(bearer, address) != 429
        assert await self.get(bearer, address) == 429


@pytest.fixture
async def redis(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[fakeredis.FakeAsyncRedis]:
    server = fakeredis.FakeAsyncRedis(decode_responses=True)
    pool = MagicMock()
    pool.client = AsyncMock(return_value=server)
    monkeypatch.setattr(rate_limit, "get_redis_pool", lambda **_: pool)
    yield server
    await server.aclose()


@pytest.fixture
def jwks_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Janua's key endpoint; the list records each call to it."""
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"keys": [_JWK]})

    def client(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(answer), **kwargs)

    monkeypatch.setattr(
        auth, "httpx", SimpleNamespace(AsyncClient=client, HTTPError=httpx.HTTPError)
    )
    return calls


@pytest.fixture
def api(
    monkeypatch: pytest.MonkeyPatch, redis: fakeredis.FakeAsyncRedis, jwks_calls: list[str]
) -> Api:
    """The app with Janua's keys already in memory, inside one clock minute."""
    monkeypatch.setattr(rate_limit, "get_settings", lambda: _SETTINGS)
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: 1_800_000_010.0))
    monkeypatch.setattr(auth, "_jwks_cache", {"keys": [_JWK]})
    monkeypatch.setattr(auth, "_jwks_cache_time", time.monotonic())
    monkeypatch.setattr(auth, "_jwks_forced_refresh_time", None)
    return Api()


async def test_people_behind_one_address_have_their_own_allowance(api: Api) -> None:
    await api.use_up(token("ana"))
    for _ in range(LIMIT):
        assert await api.get(token("luis")) == 200


async def test_signed_in_requests_leave_the_address_allowance_alone(api: Api) -> None:
    await api.use_up(token("ana"))
    assert await api.get(None) != 429


async def test_one_person_has_one_allowance_across_tokens_and_addresses(api: Api) -> None:
    assert await api.get(token("ana"), "10.0.0.1") == 200
    assert await api.get(token("ana", jti="renewed"), "10.0.0.2") == 200
    assert await api.get(token("ana", org_id="org-2"), "10.0.0.3") == 200
    assert await api.get(token("ana"), "10.0.0.4") == 429


@pytest.mark.parametrize(
    "refused",
    [
        pytest.param(lambda n: token(f"made-up-{n}", key=_OTHER_KEY), id="wrong signature"),
        pytest.param(lambda n: token(f"old-{n}", exp=int(time.time()) - 3600), id="expired"),
        pytest.param(lambda n: token(f"other-{n}", aud="another-app"), id="another audience"),
        pytest.param(lambda n: f"not-a-token-{n}", id="not a token"),
        pytest.param(lambda n: f"é.{n}.ñ", id="not even ASCII"),
    ],
)
async def test_a_token_that_does_not_verify_gives_no_new_allowance(api: Api, refused: Any) -> None:
    for n in range(LIMIT):
        assert await api.get(refused(n)) == 401
    assert await api.get(refused(LIMIT)) == 429
    assert await api.get(token("ana")) == 200


@pytest.mark.parametrize("role", ["guest", "demo"])
async def test_guest_and_demo_accounts_count_for_the_address(api: Api, role: str) -> None:
    for n in range(LIMIT):
        assert await api.get(token(f"{role}-{n}", roles=[role])) == 200
    assert await api.get(token(f"{role}-new", roles=[role])) == 429


@pytest.mark.parametrize("sub", [None, ""])
async def test_a_token_without_an_account_counts_for_the_address(api: Api, sub: str | None) -> None:
    await api.use_up(token(sub))
    assert await api.get(None) == 429


async def test_the_worker_secret_counts_for_the_address(api: Api) -> None:
    await api.use_up(WORKER_SECRET, "10.0.0.9")
    assert await api.get(WORKER_SECRET, "10.0.0.8") == 200


async def test_an_account_named_like_an_address_does_not_touch_it(api: Api) -> None:
    await api.use_up(token(OFFICE))
    assert await api.get(None) != 429


async def test_counting_never_asks_janua_for_keys(
    api: Api, monkeypatch: pytest.MonkeyPatch, jwks_calls: list[str]
) -> None:
    """Before the first key fetch the address is counted; the route fetches the keys once."""
    monkeypatch.setattr(auth, "_jwks_cache", None)
    monkeypatch.setattr(auth, "_jwks_cache_time", None)
    assert auth.signed_in_account(token("ana"), _SETTINGS) is None
    assert jwks_calls == []

    assert await api.get(token("ana")) == 200
    assert len(jwks_calls) == 1
    await api.use_up(token("ana"))
    assert len(jwks_calls) == 1


async def test_keys_past_their_hour_are_not_used(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "_jwks_cache_time", time.monotonic() - auth._JWKS_TTL_SECONDS - 1)
    assert auth.signed_in_account(token("ana"), _SETTINGS) is None


async def test_requests_pass_while_redis_is_down(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(**_: Any) -> None:
        raise ConnectionError("Redis unavailable")

    monkeypatch.setattr(rate_limit, "get_redis_pool", down)
    for _ in range(LIMIT * 2):
        assert await api.get(token("ana")) == 200


async def test_counters_expire(api: Api, redis: fakeredis.FakeAsyncRedis) -> None:
    await api.get(token("ana"))
    await api.get(None)
    window = 1_800_000_010 // 60
    keys = [f"selva:ratelimit:account:ana:{window}", f"selva:ratelimit:{OFFICE}:{window}"]
    assert sorted(await redis.keys("*")) == sorted(keys)
    for key in keys:
        assert 0 < await redis.ttl(key) <= 120
