"""Tests for GitTool safety and edge cases."""

from __future__ import annotations

import shlex
from unittest.mock import AsyncMock, Mock, patch

import pytest

from selva_workers.tools.bash_tool import BashResult
from selva_workers.tools.git_tool import GitTool


@pytest.fixture
def git_tool() -> GitTool:
    return GitTool()


def _approved(tool: GitTool, repo: str, branch: str, identity: tuple[str, str]) -> Mock:
    ok = BashResult("", "", "", 0)
    worker = Mock(
        principal_kind="worker",
        push=AsyncMock(return_value=ok),
        create_pr=AsyncMock(return_value=ok),
    )
    worker.verified_for.return_value = True
    with patch("selva_workers.tools.git_tool._worker_publication", return_value=worker):
        assert tool.prepare_publication(repo, branch, identity, approved=True)
    worker.verified_for.assert_called_once_with(repo, branch, identity)
    return worker


@pytest.mark.asyncio
async def test_commit_identity_is_scoped(git_tool: GitTool) -> None:
    git_tool.bash = AsyncMock()
    git_tool.bash.execute.return_value = BashResult("", "", "", 0)
    identity = ("Synthetic Author", "fixture@example.invalid")
    _approved(git_tool, "/repo", "selva/task-a", identity)
    result = await git_tool.commit("/repo", "Message", identity=identity)
    assert result.success
    stage, commit = git_tool.bash.execute.await_args_list
    assert stage.args == ("git -C /repo add -A",) and not stage.kwargs
    assert commit.args == ("git -C /repo commit -m Message",)
    assert commit.kwargs == {
        "env": {
            "GIT_AUTHOR_NAME": identity[0],
            "GIT_AUTHOR_EMAIL": identity[1],
            "GIT_COMMITTER_NAME": identity[0],
            "GIT_COMMITTER_EMAIL": identity[1],
        }
    }


@pytest.mark.asyncio
async def test_unconfirmed_worktree_is_retained(git_tool: GitTool) -> None:
    git_tool.bash = AsyncMock()
    with patch("selva_workers.tools.git_tool.Path"):
        result = await git_tool.cleanup_worktree("/fixture/_worktrees/selva_task-a/checkout")
    assert not result.success
    git_tool.bash.execute.assert_not_called()


@pytest.mark.asyncio
async def test_coding_commands_keep_worktree_path_intact(git_tool: GitTool) -> None:
    repo = "/fixture/review files/_worktrees/selva_task-a/checkout"
    branch = "selva/task-a"
    message = "A fixture's revision"
    git_tool.bash = AsyncMock()
    git_tool.bash.execute.return_value = BashResult("", "", "", 0)
    identity = ("Synthetic Fixture", "fixture@example.invalid")
    worker = _approved(git_tool, repo, branch, identity)
    await git_tool.commit(repo, message, identity=identity)
    await git_tool.push(repo, branch)
    worker.push.assert_awaited_once_with()
    await git_tool.create_pr(repo, branch, "Fixture's title", "It's a body")
    worker.create_pr.assert_awaited_once_with("Fixture's title", "It's a body")

    commands = [shlex.split(call.args[0]) for call in git_tool.bash.execute.await_args_list]
    assert commands == [
        ["git", "-C", repo, "add", "-A"],
        ["git", "-C", repo, "commit", "-m", message],
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identity",
    [("", "fixture@example.invalid"), ("Author", ""), ("\n", "example"), ("Author", "bad\0value")],
)
async def test_incomplete_commit_identity_is_refused(
    git_tool: GitTool, identity: tuple[str, str]
) -> None:
    git_tool.bash = AsyncMock()
    with pytest.raises(ValueError, match="Invalid Git commit identity"):
        await git_tool.commit("/repo", "Message", identity=identity)
    git_tool.bash.execute.assert_not_called()


@pytest.mark.asyncio
async def test_commit_never_inherits_an_ambient_identity(git_tool: GitTool) -> None:
    git_tool.bash = AsyncMock()
    assert not (await git_tool.commit("/repo", "Message")).success
    git_tool.bash.execute.assert_not_called()
