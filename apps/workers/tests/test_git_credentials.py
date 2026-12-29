"""Worker publication requires an independent, exact binding. No Git or account I/O."""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from selva_workers.graphs import base, coding
from selva_workers.tools import git_tool
from selva_workers.tools.bash_tool import BashResult

PATH = "/fixture/checkout"
BRANCH = "selva/task-a"
IDENTITY = ("Synthetic Fixture", "fixture@example.invalid")
OK = BashResult("fixture", "", "", 0)


def _reviewed():
    return {
        "iteration": 1,
        "worktree_path": PATH,
        "branch_name": BRANCH,
        "status": "reviewed",
        "test_results": {
            "source": "pytest",
            "return_code": 0,
            "timed_out": False,
            "passed": True,
            "iteration": 1,
        },
    }


def _worker():
    worker = Mock(principal_kind="worker")
    worker.verified_for.return_value = True
    worker.push = AsyncMock(return_value=OK)
    worker.create_pr = AsyncMock(return_value=OK)
    return worker


@pytest.mark.parametrize("configured", [False, True])
def test_unavailable_worker_preserves_checkout_even_after_approval(configured):
    settings = SimpleNamespace(git_author_name=IDENTITY[0], git_author_email=IDENTITY[1])
    if configured:
        settings.github_token = "fixture"
    with (
        patch.object(coding, "interrupt", return_value={"approved": True}) as decision,
        patch.object(coding, "approval_summary", return_value=None),
        patch("selva_workers.config.get_settings", return_value=settings),
        patch.object(
            coding.BashTool, "execute", new_callable=AsyncMock, return_value=OK
        ) as execute,
    ):
        result = unwrap(coding.push_gate)(_reviewed())
    decision.assert_called_once()
    execute.assert_not_called()
    assert result["status"] == "error"
    assert result["worktree_path"] == PATH
    assert result["result"] == {
        "error": "Dedicated worker Git integration unavailable. Worktree retained."
    }


@pytest.mark.parametrize("operation", ["git_commit", "git_push"])
@pytest.mark.parametrize("status", ["running", "approved"])
def test_generic_call_cannot_publish_or_start_sibling_work(operation, status):
    message = SimpleNamespace(tool_calls=[{"name": "bash"}, {"name": operation}])
    with patch.object(
        coding.BashTool, "execute", new_callable=AsyncMock, return_value=OK
    ) as execute:
        result = base.tool_executor({"messages": [message], "status": status})
    assert result["status"] == "blocked"
    execute.assert_not_called()


@pytest.mark.asyncio
async def test_no_ambient_identity_or_direct_publication():
    tool = git_tool.GitTool()
    tool.bash = AsyncMock()
    tool.bash.execute.return_value = OK
    assert not (await tool.commit(PATH, "Fixture", identity=IDENTITY)).success
    assert not (await tool.push(PATH, BRANCH)).success
    assert not (await tool.create_pr(PATH, BRANCH, "Title", "Body")).success
    tool.bash.execute.assert_not_called()
    assert not hasattr(tool, "configure_credentials")


@pytest.mark.parametrize(
    ("approved", "kind", "verified"),
    [
        (False, "worker", True),
        (True, "personal", True),
        (True, "worker", False),
        (True, "worker", 1),
    ],
)
def test_no_binding_for_unapproved_personal_or_unverified_workers(approved, kind, verified):
    tool = git_tool.GitTool()
    worker = _worker()
    worker.principal_kind = kind
    worker.verified_for.return_value = verified
    with patch.object(git_tool, "_worker_publication", return_value=worker) as lookup:
        assert not tool.prepare_publication(PATH, BRANCH, IDENTITY, approved=approved)
    if not approved:
        lookup.assert_not_called()
    worker.push.assert_not_called()
    worker.create_pr.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["commit", "after_stage", "push", "pr", "ok"])
async def test_every_step_requires_the_same_current_worker(step):
    worker = _worker()
    tool = git_tool.GitTool()
    tool.bash = AsyncMock()
    tool.bash.execute.return_value = OK
    with patch.object(git_tool, "_worker_publication", return_value=worker):
        assert tool.prepare_publication(PATH, BRANCH, IDENTITY, approved=True)
    if step == "commit":
        worker.principal_kind = "personal"
    if step == "after_stage":
        worker.verified_for.side_effect = [True, False]
    commit = await tool.commit(PATH, "Fixture", identity=IDENTITY)
    assert commit.success == (step not in ("commit", "after_stage"))
    assert tool.bash.execute.await_count == {"commit": 0, "after_stage": 1}.get(step, 2)
    if step == "push":
        worker.verified_for.return_value = False
    pushed = await tool.push(PATH, BRANCH)
    assert pushed.success == (step in ("pr", "ok"))
    if step == "pr":
        worker.verified_for.return_value = False
    pr = await tool.create_pr(PATH, BRANCH, "Title", "Body")
    assert pr.success == (step == "ok")
    assert not (await tool.create_pr(PATH, BRANCH, "Title", "Body")).success
    assert not (await tool.push(PATH, BRANCH)).success
    assert worker.push.await_count == int(step in ("pr", "ok"))
    assert worker.create_pr.await_count == int(step == "ok")
    assert all(c.args == (PATH, BRANCH, IDENTITY) for c in worker.verified_for.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mismatch", ["commit_path", "author", "push_path", "push_branch", "pr_path", "pr_branch"]
)
async def test_changed_target_is_never_delegated(mismatch):
    worker = _worker()
    tool = git_tool.GitTool()
    tool.bash = AsyncMock()
    tool.bash.execute.return_value = OK
    with patch.object(git_tool, "_worker_publication", return_value=worker):
        assert tool.prepare_publication(PATH, BRANCH, IDENTITY, approved=True)
    await tool.commit(
        PATH + "X" if mismatch == "commit_path" else PATH,
        "Fixture",
        identity=("Other", IDENTITY[1]) if mismatch == "author" else IDENTITY,
    )
    await tool.push(
        PATH + "X" if mismatch == "push_path" else PATH,
        BRANCH + "X" if mismatch == "push_branch" else BRANCH,
    )
    await tool.create_pr(
        PATH + "X" if mismatch == "pr_path" else PATH,
        BRANCH + "X" if mismatch == "pr_branch" else BRANCH,
        "Title",
        "Body",
    )
    if mismatch in ("commit_path", "author"):
        tool.bash.execute.assert_not_called()
    assert worker.push.await_count == int(mismatch.startswith("pr_"))
    worker.create_pr.assert_not_called()
