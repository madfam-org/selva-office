"""``POST /v1/embeddings`` applies the chat route's ``X-Sensitivity`` rule.

The outbound HTTP call is captured, so each test can say exactly where the
texts went: the configured provider, the local backend, or nowhere.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI

from madfam_inference.org_config import OrgConfig
from madfam_inference.tenant_policy import TenantPolicy, TenantPolicyBook
from madfam_inference.types import Sensitivity
from nexus_api.auth import get_current_user
from nexus_api.database import get_db
from nexus_api.routers import inference_proxy

FLOORED_ORG = "e6cbd51d-8329-4c4e-8c74-aba643ab4575"
TEXT = "Texto de prueba para el vector."
PROVIDER_URL = "https://api.openai.com/v1/embeddings"
LOCAL_URL = "http://ollama.test:11434/v1/embeddings"
LOCAL_MODEL = "local-embedder"
CONFIGURED_MODEL = "configured-embedder"
VECTORS = {
    "object": "list",
    "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
    "model": "m",
}

PRIVATE_LEVELS = ["confidential", "restricted"]
SHAREABLE_LEVELS = ["public", "internal"]

_RealAsyncClient = httpx.AsyncClient


class _Outbound:
    """Stands in for the network behind the handler's own HTTP client."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=VECTORS)

    def client(self, **kwargs: Any) -> httpx.AsyncClient:
        return _RealAsyncClient(transport=httpx.MockTransport(self.handle), **kwargs)

    @property
    def urls(self) -> list[str]:
        return [str(request.url) for request in self.requests]


async def _embed(
    outbound: _Outbound,
    headers: dict[str, str],
    *,
    org_config: OrgConfig | None = None,
    org_id: str = "platform",
    policies: TenantPolicyBook | None = None,
    path: str = "/v1/embeddings",
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    app = FastAPI()
    app.include_router(inference_proxy.router, prefix="/v1")

    async def _user() -> dict[str, Any]:
        return {"sub": "service:worker", "roles": ["service"], "org_id": org_id}

    async def _db():
        yield None

    app.dependency_overrides[get_current_user] = _user
    app.dependency_overrides[get_db] = _db

    settings = SimpleNamespace(
        org_config_path="/nonexistent/org-config.yaml",
        openai_api_key="test-key",
        deepinfra_api_key=None,
        together_api_key=None,
        fireworks_api_key=None,
        ollama_base_url="http://ollama.test:11434/",
    )
    async with _RealAsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as caller:
        with (
            patch("nexus_api.config.get_settings", return_value=settings),
            patch(
                "madfam_inference.org_config.load_org_config",
                return_value=org_config or OrgConfig(),
            ),
            patch.object(
                inference_proxy,
                "_get_tenant_policies",
                return_value=policies or TenantPolicyBook(),
            ),
            patch("httpx.AsyncClient", side_effect=outbound.client),
        ):
            return await caller.post(path, json=body or {"input": [TEXT]}, headers=headers)


@pytest.fixture()
def outbound() -> _Outbound:
    return _Outbound()


@pytest.mark.asyncio
class TestHeaderIsRequired:
    @pytest.mark.parametrize("headers", [{}, {"X-Sensitivity": ""}, {"X-Sensitivity": "  "}])
    async def test_missing_header_is_400(
        self, outbound: _Outbound, headers: dict[str, str]
    ) -> None:
        resp = await _embed(outbound, headers)
        assert resp.status_code == 400
        error = resp.json()["error"]
        assert error["code"] == "missing_sensitivity"
        for level in Sensitivity:
            assert level.value in error["message"]
        assert outbound.requests == []

    @pytest.mark.parametrize("value", ["publik", "low", "restrictedd", "public;internal"])
    async def test_invalid_header_is_400(self, outbound: _Outbound, value: str) -> None:
        resp = await _embed(outbound, {"X-Sensitivity": value})
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "invalid_sensitivity"
        assert outbound.requests == []

    @pytest.mark.parametrize("headers", [{}, {"X-Sensitivity": "publik"}])
    async def test_refusal_is_identical_to_the_chat_route(
        self, outbound: _Outbound, headers: dict[str, str]
    ) -> None:
        embeddings = await _embed(outbound, headers)
        chat = await _embed(
            outbound,
            headers,
            path="/v1/chat/completions",
            body={"messages": [{"role": "user", "content": TEXT}]},
        )
        assert (embeddings.status_code, embeddings.json()) == (chat.status_code, chat.json())


@pytest.mark.asyncio
class TestPublicAndInternal:
    @pytest.mark.parametrize("level", [*SHAREABLE_LEVELS, " Internal "])
    async def test_served_by_the_configured_provider(self, outbound: _Outbound, level: str) -> None:
        resp = await _embed(outbound, {"X-Sensitivity": level})
        assert resp.status_code == 200
        assert resp.json() == VECTORS
        assert outbound.urls == [PROVIDER_URL]

    @pytest.mark.parametrize("level", SHAREABLE_LEVELS)
    async def test_a_local_model_does_not_change_them(
        self, outbound: _Outbound, level: str
    ) -> None:
        config = OrgConfig(local_embedding_model=LOCAL_MODEL)
        resp = await _embed(outbound, {"X-Sensitivity": level}, org_config=config)
        assert resp.status_code == 200
        assert outbound.urls == [PROVIDER_URL]

    async def test_provider_failure_keeps_the_502(self, outbound: _Outbound) -> None:
        outbound.status = 500
        resp = await _embed(outbound, {"X-Sensitivity": "internal"})
        assert resp.status_code == 502
        assert resp.json()["error"]["code"] == "embedding_error"


@pytest.mark.asyncio
class TestModelChoice:
    """``auto`` or no model means the org-config's, as on the chat route."""

    @pytest.mark.parametrize("fields", [{"model": "auto"}, {}, {"model": ""}])
    async def test_auto_or_no_model_uses_the_configured_one(
        self, outbound: _Outbound, fields: dict[str, str]
    ) -> None:
        resp = await _embed(
            outbound,
            {"X-Sensitivity": "internal"},
            org_config=OrgConfig(embedding_model=CONFIGURED_MODEL),
            body={"input": [TEXT], **fields},
        )
        assert resp.status_code == 200
        assert outbound.urls == [PROVIDER_URL]
        assert json.loads(outbound.requests[0].content)["model"] == CONFIGURED_MODEL

    async def test_a_named_model_reaches_the_provider_unchanged(self, outbound: _Outbound) -> None:
        resp = await _embed(
            outbound,
            {"X-Sensitivity": "internal"},
            org_config=OrgConfig(embedding_model=CONFIGURED_MODEL),
            body={"input": [TEXT], "model": "named-embedder"},
        )
        assert resp.status_code == 200
        assert json.loads(outbound.requests[0].content)["model"] == "named-embedder"

    @pytest.mark.parametrize("level", PRIVATE_LEVELS)
    async def test_auto_is_the_local_model_for_private_levels(
        self, outbound: _Outbound, level: str
    ) -> None:
        resp = await _embed(
            outbound,
            {"X-Sensitivity": level},
            org_config=OrgConfig(
                embedding_model=CONFIGURED_MODEL, local_embedding_model=LOCAL_MODEL
            ),
            body={"input": [TEXT], "model": "auto"},
        )
        assert resp.status_code == 200
        assert outbound.urls == [LOCAL_URL]
        assert json.loads(outbound.requests[0].content)["model"] == LOCAL_MODEL


@pytest.mark.asyncio
class TestConfidentialAndRestricted:
    @pytest.mark.parametrize("level", PRIVATE_LEVELS)
    async def test_refused_without_a_local_backend(
        self, outbound: _Outbound, level: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger=inference_proxy.logger.name):
            resp = await _embed(outbound, {"X-Sensitivity": level})
        assert resp.status_code == 503
        error = resp.json()["error"]
        assert error["code"] == "local_backend_unavailable"
        assert level in error["message"]
        assert "local_embedding_model" in error["message"]
        assert outbound.requests == []
        assert TEXT not in caplog.text

    @pytest.mark.parametrize("level", PRIVATE_LEVELS)
    async def test_served_only_by_the_local_backend(self, outbound: _Outbound, level: str) -> None:
        """The client's `model` cannot steer the call to a provider's model."""
        resp = await _embed(
            outbound,
            {"X-Sensitivity": level},
            org_config=OrgConfig(local_embedding_model=LOCAL_MODEL),
            body={"input": [TEXT], "model": "text-embedding-3-large"},
        )
        assert resp.status_code == 200
        assert outbound.urls == [LOCAL_URL]
        assert f'"{LOCAL_MODEL}"' in outbound.requests[0].content.decode()
        assert "test-key" not in str(outbound.requests[0].headers.raw)

    @pytest.mark.parametrize("level", PRIVATE_LEVELS)
    async def test_local_failure_is_a_503_with_no_second_attempt(
        self, outbound: _Outbound, level: str
    ) -> None:
        outbound.status = 500
        resp = await _embed(
            outbound,
            {"X-Sensitivity": level},
            org_config=OrgConfig(local_embedding_model=LOCAL_MODEL),
        )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "local_backend_unavailable"
        assert outbound.urls == [LOCAL_URL]


@pytest.mark.asyncio
class TestLevelIsRaised:
    @pytest.mark.parametrize("declared", SHAREABLE_LEVELS)
    async def test_tenant_floor_applies(self, outbound: _Outbound, declared: str) -> None:
        policy = TenantPolicy(org_id=FLOORED_ORG, sensitivity_floor=Sensitivity.RESTRICTED)
        policies = TenantPolicyBook(tenants={FLOORED_ORG: policy})
        resp = await _embed(
            outbound, {"X-Sensitivity": declared}, org_id=FLOORED_ORG, policies=policies
        )
        assert resp.status_code == 503
        assert outbound.requests == []

        other = await _embed(outbound, {"X-Sensitivity": declared}, policies=policies)
        assert other.status_code == 200

    async def test_pseudonymized_header_is_served_as_restricted(self, outbound: _Outbound) -> None:
        resp = await _embed(outbound, {"X-Sensitivity": "internal", "X-Pseudonymized": "true"})
        assert resp.status_code == 503
        assert "'restricted'" in resp.json()["error"]["message"]
        assert outbound.requests == []
