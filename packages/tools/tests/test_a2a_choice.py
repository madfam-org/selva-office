"""An external task must never infer its execution kind."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from selva_tools.builtins.a2a_tool import CallExternalAgentTool

ARGS = {"agent_url": "https://example.invalid/a2a", "task_description": "Example"}


def test_tool_schema_requires_graph_without_default():
    schema = CallExternalAgentTool().parameters_schema()
    assert "graph_type" in schema["required"]
    assert "default" not in schema["properties"]["graph_type"]


@pytest.mark.parametrize("args", [{}, *({"graph_type": k} for k in (None, "", "  ", 7, []))])
async def test_invalid_kind_does_not_start_discovery(args):
    with patch("selva_a2a.A2AClient") as create:
        result = await CallExternalAgentTool().execute(**ARGS, **args)
        create.assert_not_called()
        assert not result.success
        assert "graph_type" in result.error


@pytest.mark.parametrize("kind", ["research", "project", "remote-specific"])
async def test_explicit_remote_kind_is_sent_unchanged(kind):
    with patch("selva_a2a.A2AClient") as create:
        client = create.return_value
        client.discover = AsyncMock(return_value=SimpleNamespace(name="Example", capabilities=[]))
        client.send_task = AsyncMock(
            return_value=SimpleNamespace(task_id="example", status="queued")
        )
        result = await CallExternalAgentTool().execute(**ARGS, graph_type=kind)
        assert result.success
        client.send_task.assert_awaited_once()
        assert client.send_task.await_args.args[1].graph_type == kind
