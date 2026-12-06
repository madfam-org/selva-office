"""Tests for git credential isolation (no os.environ pollution)."""

from __future__ import annotations

import os
import sys

import pytest

from selva_workers.tools.bash_tool import BashResult, BashTool
from selva_workers.tools.git_tool import GitTool


@pytest.mark.asyncio
async def test_bash_execute_with_custom_env():
    """BashTool.execute() hands custom env to the child without polluting os.environ.

    BashTool runs without a shell, so the child reads the variable from its
    own environment rather than from shell expansion.
    """
    tool = BashTool(timeout_seconds=5)
    result = await tool.execute(
        f"{sys.executable} -c \"print(__import__('os').environ['MY_TEST_VAR'])\"",
        env={"MY_TEST_VAR": "hello123"},
    )
    assert result.success, result.stderr
    assert result.stdout.strip() == "hello123"
    assert "MY_TEST_VAR" not in os.environ


@pytest.mark.asyncio
async def test_bash_execute_does_not_expand_variables():
    """No shell runs, so ``$NAME`` in the command reaches the program literally."""
    tool = BashTool(timeout_seconds=5)
    result = await tool.execute("echo $MY_TEST_VAR", env={"MY_TEST_VAR": "hello123"})
    assert result.success, result.stderr
    assert result.stdout.strip() == "$MY_TEST_VAR"


@pytest.mark.asyncio
async def test_bash_execute_without_custom_env():
    """BashTool.execute() works normally without env kwarg."""
    tool = BashTool(timeout_seconds=5)
    result = await tool.execute("echo ok")
    assert result.success
    assert "ok" in result.stdout


@pytest.mark.asyncio
async def test_create_pr_passes_token_via_env():
    """GitTool.create_pr() passes GH_TOKEN via subprocess env, not os.environ."""
    git_tool = GitTool()

    captured_env = {}
    captured_allow = []

    async def mock_execute(command, *, env=None, allow_sensitive=False):
        if "gh pr create" in command:
            captured_env.update(env or {})
            captured_allow.append(allow_sensitive)
        return BashResult(command=command, stdout="", stderr="", return_code=0)

    git_tool.bash.execute = mock_execute

    await git_tool.create_pr(
        "/tmp/repo",
        "feature/test",
        "Test PR",
        "Test body",
        token="ghp_test_token_123",
    )

    assert captured_env.get("GH_TOKEN") == "ghp_test_token_123"
    assert captured_allow == [True]
    assert os.environ.get("GH_TOKEN") != "ghp_test_token_123"


@pytest.mark.asyncio
async def test_create_pr_without_token():
    """GitTool.create_pr() works without a token (env=None)."""
    git_tool = GitTool()

    captured_env = {"sentinel": True}

    async def mock_execute(command, *, env=None, allow_sensitive=False):
        if "gh pr create" in command:
            assert allow_sensitive is False
            captured_env.clear()
            if env:
                captured_env.update(env)
        return BashResult(command=command, stdout="", stderr="", return_code=0)

    git_tool.bash.execute = mock_execute

    await git_tool.create_pr(
        "/tmp/repo",
        "feature/test",
        "Test PR",
        "Test body",
    )

    # No GH_TOKEN should be in env
    assert "GH_TOKEN" not in captured_env
