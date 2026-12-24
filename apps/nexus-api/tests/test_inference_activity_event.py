"""The activity event of an inference call, from the gateway to the events API.

The gateway posts the event with ``httpx``; here that request is caught and sent
on to the real nexus-api app, exactly as it was built.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from madfam_inference.types import InferenceResponse
from nexus_api.auth import get_current_user
from nexus_api.config import get_settings
from nexus_api.database import get_db
from nexus_api.models import ComputeTokenLedger, TaskEvent
from nexus_api.routers import inference_proxy

_WORKER_TOKEN = "test-worker-token"  # noqa: S105


class _Router:
    """Answers at once, whole or as a stream."""

    async def complete(self, request: Any) -> InferenceResponse:
        return InferenceResponse(
            content="Hello",
            model="llama3.1:8b",
            provider="ollama",
            usage={"input_tokens": 40, "output_tokens": 12},
        )

    async def stream(self, request: Any, on_usage: Any = None) -> AsyncIterator[str]:
        yield "Hello"
        on_usage(
            SimpleNamespace(
                input_tokens=40, output_tokens=12, model="llama3.1:8b", provider="ollama"
            )
        )


class _Posted:
    """What the gateway sent, from which thread, and what it got back."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.threads: list[int] = []
        self.status = 201

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        kwargs.pop("timeout")
        request = httpx.Request("POST", url, **kwargs)
        self.threads.append(threading.get_ident())
        self.requests.append(request)
        return httpx.Response(self.status, request=request)

    async def first(self) -> httpx.Request:
        async with asyncio.timeout(5):
            while not self.requests:
                await asyncio.sleep(0.01)
        return self.requests[0]


@pytest.fixture()
def posted(monkeypatch: pytest.MonkeyPatch) -> _Posted:
    monkeypatch.setenv("NEXUS_API_URL", "http://test")
    monkeypatch.setenv("WORKER_API_TOKEN", _WORKER_TOKEN)
    monkeypatch.setattr(get_settings(), "worker_api_token", _WORKER_TOKEN)
    monkeypatch.setattr(get_settings(), "dev_auth_bypass", False)
    posted = _Posted()
    monkeypatch.setattr(httpx, "post", posted.post)
    return posted


async def _infer(user: dict[str, Any], *, stream: bool = False) -> httpx.Response:
    gateway = FastAPI()
    gateway.include_router(inference_proxy.router, prefix="/v1")
    gateway.dependency_overrides[get_current_user] = lambda: user
    gateway.dependency_overrides[get_db] = lambda: None
    with (
        patch.object(inference_proxy, "_get_router", return_value=_Router()),
        patch.object(inference_proxy, "_record_usage", new=AsyncMock()),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway), base_url="http://gateway"
        ) as http:
            return await http.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "Hi"}], "stream": stream},
                headers={"X-Sensitivity": "public"},
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("user", "org_id"),
    [
        ({"sub": "service-account:reports", "org_id": "org-a"}, "org-a"),
        ({"sub": "service:worker"}, "platform"),
    ],
)
async def test_the_event_is_saved_for_the_organization_that_called(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    posted: _Posted,
    user: dict[str, Any],
    org_id: str,
    stream: bool,
) -> None:
    assert (await _infer(user, stream=stream)).status_code == 200

    answer = await client.send(await posted.first())
    assert answer.status_code == 201, answer.text

    [event] = (await db_session.execute(select(TaskEvent))).scalars()
    assert event.org_id == org_id
    assert (event.event_type, event.event_category) == ("service_call", "inference_proxy")
    assert (event.provider, event.model, event.token_count) == ("ollama", "llama3.1:8b", 52)
    # Who and how much, never what was said.
    assert event.payload == {"caller": user["sub"], "prompt_tokens": 40, "completion_tokens": 12}
    # The usage ledger has its own writer: a stream writes its one row, the event none.
    ledger = (await db_session.execute(select(ComputeTokenLedger))).scalars().all()
    assert len(ledger) == int(stream)


@pytest.mark.asyncio
async def test_sending_the_event_does_not_hold_up_other_requests(posted: _Posted) -> None:
    await _infer({"sub": "u1", "org_id": "org-a"})
    await posted.first()
    assert posted.threads != [threading.get_ident()]


@pytest.mark.asyncio
async def test_an_event_that_is_not_saved_leaves_a_warning(
    posted: _Posted, caplog: pytest.LogCaptureFixture
) -> None:
    posted.status = 307
    with caplog.at_level(logging.WARNING, logger="nexus_api.service_tracking"):
        assert (await _infer({"sub": "u1", "org_id": "org-a"})).status_code == 200
        await posted.first()
        async with asyncio.timeout(5):
            while not caplog.records:
                await asyncio.sleep(0.01)
    assert "not saved" in caplog.text
    assert _WORKER_TOKEN not in caplog.text
