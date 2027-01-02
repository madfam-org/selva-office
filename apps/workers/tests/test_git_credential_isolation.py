"""Tests for git credential isolation (no os.environ pollution)."""

from __future__ import annotations

import os
import sys

import pytest

from selva_workers.tools.bash_tool import BashTool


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
