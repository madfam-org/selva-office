"""A status read must preserve the observed state of the existing task."""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from selva_a2a.client import A2AClient
from selva_a2a.schema import TaskResponse


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "running", "completed", "failed", "cancelled"])
async def test_read_existing_task(status: str) -> None:
    calls = []

    def lookup(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"task_id": "known", "status": status})

    transport = httpx.MockTransport(lookup)
    session = httpx.AsyncClient(transport=transport)
    with patch("selva_a2a.client.httpx.AsyncClient", return_value=session):
        observed = await A2AClient().get_task("https://agent.example/a2a", "known")
    assert calls == [("GET", "/a2a/tasks/known")]
    assert observed.task_id == "known"
    assert observed.status.value == status
    assert observed.result is None and observed.error is None


def test_unknown_state_does_not_become_a_terminal_outcome() -> None:
    with pytest.raises(ValidationError):
        TaskResponse.model_validate({"task_id": "known", "status": "unknown"})
