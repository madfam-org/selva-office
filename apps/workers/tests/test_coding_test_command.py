"""The coding graph's test node runs pytest with a working directory."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from selva_workers.tools.bash_tool import _FORBIDDEN_RAW_COMMAND_CHARS, BashTool


def test_test_command_has_no_shell_operators() -> None:
    from selva_workers.graphs.coding import TEST_COMMAND

    assert not any(ch in TEST_COMMAND for ch in _FORBIDDEN_RAW_COMMAND_CHARS)
    assert "cd " not in TEST_COMMAND


def test_test_command_uses_the_worker_interpreter() -> None:
    from selva_workers.graphs.coding import TEST_COMMAND

    assert shlex.split(TEST_COMMAND)[:3] == [sys.executable, "-m", "pytest"]


def _worktree_with_passing_test(tmp_path: Path) -> Path:
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    (worktree / "test_example.py").write_text("def test_ok():\n    assert True\n")
    return worktree


def _wrong_python_first_on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Put a ``python`` first on PATH that always fails.

    The test command must not depend on which ``python`` the child's PATH
    resolves to, so these tests pass only if it names the worker's own
    interpreter.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("python", "python3"):
        fake = bin_dir / name
        fake.write_text("#!/bin/sh\necho 'wrong interpreter' >&2\nexit 3\n")
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.mark.asyncio
async def test_bash_tool_accepts_and_runs_test_command_in_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from selva_workers.graphs.coding import TEST_COMMAND

    worktree = _worktree_with_passing_test(tmp_path)
    _wrong_python_first_on_path(monkeypatch, tmp_path)

    result = await BashTool(allowed_cwd=str(worktree), timeout_seconds=120).execute(
        f"{TEST_COMMAND} -p no:cacheprovider"
    )
    assert result.return_code != 126, result.stderr
    assert result.success, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_test_node_runs_pytest_in_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import selva_workers.graphs.coding as coding

    worktree = _worktree_with_passing_test(tmp_path)
    _wrong_python_first_on_path(monkeypatch, tmp_path)

    def make_runner(*, allowed_cwd: str) -> BashTool:
        return BashTool(allowed_cwd=allowed_cwd, timeout_seconds=120)

    with (
        patch.object(coding, "BashTool", side_effect=make_runner) as tool,
        patch("selva_workers.event_emitter.emit_event", new_callable=AsyncMock),
        patch(
            "selva_workers.config.get_settings",
            return_value=MagicMock(nexus_api_url="http://test:4300"),
        ),
    ):
        result = coding.test(
            {
                "messages": [],
                "iteration": 1,
                "worktree_path": str(worktree),
                "task_id": "t1",
                "agent_id": "a1",
            }
        )

    tool.assert_called_once_with(allowed_cwd=str(worktree))
    assert result["test_results"]["source"] == "pytest"
    assert result["test_results"]["passed"] is True
    assert "1 passed" in result["test_results"]["raw_output"]
