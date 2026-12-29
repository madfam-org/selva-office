"""Tests for BashTool sandbox hardening."""

from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from selva_workers.tools.bash_tool import BashTool


@pytest.fixture(autouse=True)
def spawn(monkeypatch: pytest.MonkeyPatch):
    """Observe process arguments without starting a child or creating a tool home."""
    process = MagicMock(returncode=0)
    process.communicate = AsyncMock(return_value=(b"fixture output\n", b""))
    execute = AsyncMock(return_value=process)
    shell = AsyncMock(side_effect=AssertionError("Unexpected shell execution"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", execute)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", shell)
    monkeypatch.setattr("selva_tools.subprocess_env.tool_home", lambda: "/fixture/home")
    yield execute
    shell.assert_not_called()


@pytest.mark.asyncio
async def test_blocks_cd_dotdot():
    """BashTool blocks 'cd ..' when allowed_cwd is set."""
    tool = BashTool(allowed_cwd="/tmp")
    result = await tool.execute("cd .. && ls")
    assert result.return_code == 126
    assert "directory traversal" in result.stderr.lower() or "blocked" in result.stderr.lower()


@pytest.mark.asyncio
async def test_configured_subdirectory_is_the_child_cwd(spawn: AsyncMock) -> None:
    subdir = "/fixture/sub directory"
    result = await BashTool(allowed_cwd=subdir).execute('fixture-tool "two words"')

    assert result.success
    spawn.assert_awaited_once()
    assert spawn.await_args.args == ("fixture-tool", "two words")
    assert spawn.await_args.kwargs["cwd"] == subdir
    spawn.return_value.communicate.assert_awaited_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("cwd", [None, "/fixture/sub directory"])
async def test_command_chaining_is_refused_before_spawn(spawn: AsyncMock, cwd: str | None) -> None:
    result = await BashTool(allowed_cwd=cwd).execute("fixture-tool && fixture-tool")

    assert result.return_code == 126
    assert "unsupported shell metacharacter" in result.stderr
    spawn.assert_not_called()


@pytest.mark.asyncio
async def test_env_param_does_not_leak(spawn: AsyncMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Arguments stay literal. Explicit child values last for one invocation."""
    name = "SELVA_FIXTURE_VALUE"
    monkeypatch.setenv(name, "parent")
    tool = BashTool()
    command = "fixture-tool $SELVA_FIXTURE_VALUE"
    first = await tool.execute(command, env={name: "child"})
    second = await tool.execute(command)

    assert first.success and second.success
    given, omitted = spawn.await_args_list
    assert given.args == omitted.args == ("fixture-tool", "$SELVA_FIXTURE_VALUE")
    assert given.kwargs["env"][name] == "child"
    assert name not in omitted.kwargs["env"]
    assert os.environ[name] == "parent"
