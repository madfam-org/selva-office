"""Task ownership, successful Git reports and retention, with no shell or Git I/O."""

from __future__ import annotations

import shlex
from pathlib import PurePosixPath
from unittest.mock import AsyncMock, Mock

import pytest

from selva_workers.tools import git_tool
from selva_workers.tools.bash_tool import BashResult

BRANCH = "selva/task-example"
REPO = "/fixture/repo"
RESERVATION = "/fixture/_worktrees/selva_task-example"
WT = f"{RESERVATION}/checkout"
PATHS = f"{WT}\n{REPO}/.git\n"
CLEAN = (
    f"# branch.oid {'a' * 40}\n"
    f"# branch.head {BRANCH}\n"
    f"# branch.upstream origin/{BRANCH}\n"
    "# branch.ab +0 -0\n"
)


def _out(text="", *, code=0, warning="", timeout=False):
    return BashResult("fixture", text, warning, code, timed_out=timeout)


@pytest.fixture
def tool(monkeypatch):
    reserved = set()

    class FakePath(PurePosixPath):
        def resolve(self, **kwargs):
            return self

        def mkdir(self, *, exist_ok=False, **kwargs):
            if self in reserved and not exist_ok:
                raise FileExistsError
            reserved.add(self)

        def exists(self):
            return self in reserved or str(self) == f"{REPO}/.git"

        def is_symlink(self):
            return False

        def is_file(self):
            return str(self) == f"{WT}/.git"

        def is_dir(self):
            return str(self) == f"{REPO}/.git"

    monkeypatch.setattr(git_tool, "Path", FakePath)
    # Also keep a regression in the previous removal fallback harmless.
    monkeypatch.setattr(git_tool, "shutil", Mock(), raising=False)
    instance = git_tool.GitTool()
    instance.bash.execute = AsyncMock()
    return instance


async def _acknowledge(tool, outcome=None):
    # Exercise the real transition from a confirmed commit with no Git transport.
    worker = Mock(principal_kind="worker", push=AsyncMock(return_value=outcome or _out()))
    worker.verified_for.return_value = True
    tool._committed = git_tool._Binding(worker, WT, BRANCH, ("Fixture", "fixture@example.invalid"))
    await tool.push(WT, BRANCH)
    worker.push.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_repeated_task_cannot_take_an_empty_reservation(tool):
    tool.bash.execute.return_value = _out()
    assert await tool.create_worktree(REPO, BRANCH) == WT
    with pytest.raises(FileExistsError):
        await tool.create_worktree(REPO, BRANCH)
    tool.bash.execute.assert_awaited_once()
    assert shlex.split(tool.bash.execute.await_args.args[0]) == [
        "git",
        "-C",
        REPO,
        "worktree",
        "add",
        "-b",
        BRANCH,
        "--",
        WT,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [_out(code=1), _out(timeout=True), OSError()])
async def test_creation_failure_keeps_reservation_and_never_retries(tool, outcome):
    tool.bash.execute.side_effect = [outcome]
    with pytest.raises((OSError, RuntimeError)):
        await tool.create_worktree(REPO, BRANCH)
    with pytest.raises(FileExistsError):
        await tool.create_worktree(REPO, BRANCH)
    tool.bash.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_success_requires_a_linked_checkout(tool, monkeypatch):
    monkeypatch.setattr(git_tool.Path, "is_file", lambda self: False)
    tool.bash.execute.return_value = _out()
    with pytest.raises(RuntimeError):
        await tool.create_worktree(REPO, BRANCH)
    tool.bash.execute.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("push", [_out(code=1), _out(timeout=True)])
async def test_failed_push_invalidates_previous_confirmation(tool, push):
    await _acknowledge(tool)
    await _acknowledge(tool, push)
    assert not (await tool.cleanup_worktree(WT)).success
    tool.bash.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [RESERVATION, "/fixture/other/checkout"])
async def test_confirmation_is_specific_to_the_pushed_path(tool, target):
    await _acknowledge(tool)
    assert not (await tool.cleanup_worktree(target)).success
    tool.bash.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "paths",
    [
        _out(code=1),
        _out(),
        _out(PATHS.replace(REPO, "/another/repo")),
        _out(PATHS.replace(WT, REPO)),
        _out(PATHS, warning="incomplete"),
    ],
)
async def test_ambiguous_ownership_never_removes(tool, paths):
    tool.bash.execute.side_effect = [paths]
    await _acknowledge(tool)
    assert not (await tool.cleanup_worktree(WT)).success
    assert tool.bash.execute.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        _out(code=1),
        _out(CLEAN, timeout=True),
        _out(CLEAN, warning="incomplete"),
        _out(CLEAN.replace(" +0 -0", " +1 -0")),
        _out(CLEAN.replace(" +0 -0", " +0 -1")),
        _out(CLEAN.replace("origin/", "other/")),
        _out(CLEAN.replace(BRANCH, "other")),
        _out(CLEAN.split("# branch.upstream")[0]),
        _out(CLEAN + "? unsaved\n"),
        _out(CLEAN + "! ignored\n"),
        _out(CLEAN + "1 .M tracked\n"),
        _out(CLEAN + "1 M. staged\n"),
    ],
)
async def test_uncertain_or_dirty_status_preserves_work(tool, status):
    tool.bash.execute.side_effect = [_out(PATHS), status]
    await _acknowledge(tool)
    assert not (await tool.cleanup_worktree(WT)).success
    assert tool.bash.execute.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("removal", [_out(), _out(code=1), _out(timeout=True)])
async def test_cleanup_returns_only_the_first_normal_removal_result(tool, removal):
    tool.bash.execute.side_effect = [_out(PATHS), _out(CLEAN), removal]
    await _acknowledge(tool)
    assert await tool.cleanup_worktree(WT) is removal
    assert not (await tool.cleanup_worktree(WT)).success
    commands = [shlex.split(call.args[0]) for call in tool.bash.execute.await_args_list]
    assert len(commands) == 3
    assert commands[0][-4:] == [
        "rev-parse",
        "--path-format=absolute",
        "--show-toplevel",
        "--git-common-dir",
    ]
    assert {
        "--porcelain=v2",
        "--untracked-files=all",
        "--ignored=matching",
        "--ignore-submodules=none",
    } <= set(commands[1])
    assert commands[2] == ["git", "-C", REPO, "worktree", "remove", "--", WT]
