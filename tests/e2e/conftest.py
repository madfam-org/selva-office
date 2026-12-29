"""Opt-in in-process gateway fixtures. No application lifespan or worker."""

import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient


class GatewayIO:
    """Keep the real request, routing and validation code. Replace external I/O only."""

    target = "https://example.com"
    task_id = "fixture-acp"

    def __init__(self):
        self.settings = SimpleNamespace()
        self.task = Mock(spec_set=["delay"])
        self.task.delay.return_value = SimpleNamespace(id=self.task_id)
        self.memory = Mock(spec_set=["insert_transcript", "fts_search"])
        self.resolve = Mock(
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        )

    def assert_idle(self):
        self.resolve.assert_not_called()
        assert not self.task.mock_calls
        assert not self.memory.mock_calls

    def assert_acp(self, response, channel):
        assert response.status_code == 200
        data = response.json()
        if channel == "mattermost":
            assert data["response_type"] == "ephemeral"
            assert self.task_id in data["text"]
            assert self.target in data["text"]
        else:
            assert data == {"status": "success", "action": "acp_triggered", "task_id": self.task_id}
        self.resolve.assert_called_once_with("example.com", None)
        self.task.delay.assert_called_once_with(self.target)
        self.memory.insert_transcript.assert_called_once()
        entry = self.memory.insert_transcript.call_args.kwargs
        assert entry["run_id"] == self.task_id
        assert entry["agent_role"] == f"gateway-{channel}"
        assert entry["role"] == "user"
        assert self.target in entry["content"]


@pytest.fixture
def gateway_io(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from nexus_api.middleware import audit, rate_limit
    from nexus_api.routers import gateway

    io = GatewayIO()
    monkeypatch.setattr(gateway, "get_settings", lambda: io.settings)
    monkeypatch.setattr(gateway, "run_acp_workflow_task", io.task)
    monkeypatch.setattr(gateway, "memory_store", io.memory)
    # Only the gateway's resolver is synthetic. The URL validator still runs.
    monkeypatch.setattr(
        gateway, "socket", SimpleNamespace(getaddrinfo=io.resolve, gaierror=socket.gaierror)
    )

    # One request per test, on its own empty Redis counter. Exercise the real
    # middleware without depending on its Redis-unavailable fallback.
    pipeline = SimpleNamespace(
        incr=AsyncMock(), expire=AsyncMock(), execute=AsyncMock(return_value=[1, True])
    )
    client = SimpleNamespace(pipeline=lambda: pipeline)
    redis = SimpleNamespace(client=AsyncMock(return_value=client))
    monkeypatch.setattr(rate_limit, "get_redis_pool", lambda *, url: redis)

    # Keep the audit decision but do not open a database for the background insert.
    io.audit = AsyncMock()
    monkeypatch.setattr(audit, "_insert_audit_log", io.audit)
    yield io
    pipeline.incr.assert_awaited_once()
    pipeline.expire.assert_awaited_once()
    pipeline.execute.assert_awaited_once()


@pytest.fixture
def gateway_client(gateway_io):
    from nexus_api.main import app

    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
async def gateway_async_client(gateway_io):
    from nexus_api.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver", trust_env=False
    ) as client:
        yield client
