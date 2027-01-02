"""Coding outcomes must be supported by this iteration and a human decision."""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langgraph.graph import END

from selva_permissions.types import PermissionLevel
from selva_workers.graphs import coding
from selva_workers.tools.bash_tool import BashResult


def _result(code=0, stdout="1 passed", timeout=False):
    return BashResult("tool", stdout, "private diagnostic", code, timed_out=timeout)


def _state():
    return {
        "iteration": 1,
        "worktree_path": "isolated",
        "branch_name": "topic",
        "status": "reviewed",
        "test_results": {
            "source": "pytest",
            "return_code": 0,
            "timed_out": False,
            "passed": True,
            "iteration": 1,
        },
    }


@pytest.fixture
def approved():
    git = MagicMock()
    git.prepare_publication.return_value = True
    for operation in ("commit", "push", "create_pr", "cleanup_worktree"):
        setattr(git, operation, AsyncMock(return_value=_result()))
    with (
        patch.object(coding, "interrupt", return_value={"approved": True}) as decision,
        patch.object(coding, "approval_summary", return_value=None),
        patch("selva_workers.tools.git_tool.GitTool", return_value=git),
        patch("selva_workers.config.get_settings") as settings,
    ):
        settings.return_value.github_token = None
        settings.return_value.git_author_name = "Synthetic Fixture"
        settings.return_value.git_author_email = "fixture@example.invalid"
        yield git, decision


@pytest.mark.parametrize(
    ("outcome", "iteration", "route"),
    [
        (_result(0, "3 passed, 1 skipped in 0.1s"), 1, "ui_audit"),
        (_result(1, "1 failed, 2 passed"), 2, "implement"),
        (_result(1, "1 failed, 2 passed"), 3, END),
        (_result(1, ""), 1, END),
        (_result(0, "1 failed, 2 passed"), 1, END),
        (_result(0, "1 skipped"), 1, END),
        (_result(0, "not 1 passed"), 1, END),
        (_result(0, "0 passed"), 1, END),
        (
            _result(0, "3 failed in an earlier message\n================ 1 passed in 1s ==="),
            1,
            "ui_audit",
        ),
        (_result(5, "no tests ran"), 1, END),
        (_result(126), 1, END),
        (_result(timeout=True), 1, END),
        (RuntimeError("private diagnostic"), 1, END),
    ],
)
def test_only_current_pytest_outcome_can_advance(outcome, iteration, route):
    execute = AsyncMock(side_effect=[outcome])
    with patch.object(coding.BashTool, "execute", execute):
        result = unwrap(coding.test)({**_state(), "iteration": iteration})
    execute.assert_awaited_once_with(coding.TEST_COMMAND)
    assert coding._route_after_test(result) == route
    if route == END:
        assert result["status"] == "error"
        assert "private diagnostic" not in str(result["result"])


@pytest.mark.parametrize(
    "override",
    [
        {"test_results": None},
        {"test_results": {"source": "simulated", "passed": True}},
        {"iteration": 2},
        {"status": "blocked"},
        {"worktree_path": None},
        {"branch_name": None},
    ],
)
def test_missing_or_stale_evidence_stops_before_interrupt(approved, override):
    git, decision = approved
    result = unwrap(coding.push_gate)({**_state(), **override})
    assert result["status"] == "error"
    decision.assert_not_called()
    assert not git.mock_calls


@pytest.mark.parametrize("answer", [None, {}, {"approved": "false"}, {"approved": 1}])
def test_only_explicit_approval_allows_git(approved, answer):
    git, decision = approved
    decision.return_value = answer
    result = unwrap(coding.push_gate)(_state())
    assert result["status"] == "denied"
    assert result["worktree_path"] == "isolated"
    assert not git.mock_calls


@pytest.mark.parametrize(
    "name,email", [("", "fixture@example.invalid"), ("Fixture", " "), (None, None)]
)
def test_missing_identity_retains_work_without_staging(name, email):
    settings = SimpleNamespace(github_token=None, git_author_name=name, git_author_email=email)
    with (
        patch.object(coding, "interrupt", return_value={"approved": True}) as decision,
        patch.object(coding, "approval_summary", return_value=None),
        patch("selva_workers.config.get_settings", return_value=settings),
        patch.object(coding.BashTool, "execute", new_callable=AsyncMock) as execute,
    ):
        result = unwrap(coding.push_gate)(_state())
    decision.assert_called_once()
    execute.assert_not_called()
    assert result["status"] == "error"
    assert result["worktree_path"] == "isolated"
    assert "coding" not in result["result"]


@pytest.mark.parametrize("stage", ["commit", "push"])
@pytest.mark.parametrize(
    "bad", [_result(1), _result(timeout=True), RuntimeError("private diagnostic")]
)
def test_failed_git_retains_work_and_never_repeats(approved, stage, bad):
    git, decision = approved
    getattr(git, stage).side_effect = [bad]
    result = unwrap(coding.push_gate)(_state())
    decision.assert_called_once()
    stages = ["prepare_publication", "commit", "push"]
    assert [call[0] for call in git.mock_calls] == stages[: stages.index(stage) + 1]
    assert result["status"] == "error"
    assert result["worktree_path"] == "isolated"
    assert "coding" not in result["result"]
    assert "private diagnostic" not in str(result["result"])


@pytest.mark.parametrize("failure", [None, "create_pr", "cleanup_worktree"])
def test_push_receipt_excludes_optional_followups(approved, failure):
    git, decision = approved
    if failure:
        getattr(git, failure).side_effect = RuntimeError("private diagnostic")
    result = unwrap(coding.push_gate)(_state())
    decision.assert_called_once()
    assert result["status"] == "pushed"
    assert result["result"] == {
        "coding": {
            "test_source": "pytest",
            "test_exit": 0,
            "tests_passed": True,
            "approved": True,
            "commit_exit": 0,
            "push_exit": 0,
            "pushed": True,
        }
    }
    assert result["worktree_path"] == ("isolated" if failure else None)
    assert git.commit.await_args.kwargs["identity"] == (
        "Synthetic Fixture",
        "fixture@example.invalid",
    )
    git.prepare_publication.assert_called_once_with(
        "isolated", "topic", git.commit.await_args.kwargs["identity"], approved=True
    )
    git.push.assert_awaited_once_with("isolated", "topic")
    git.create_pr.assert_awaited_once()
    assert git.cleanup_worktree.await_count == int(failure != "create_pr")


@pytest.mark.parametrize("payload", [None, '{"files":[]}', '{"files":[{"path":"missing"}]}'])
def test_missing_generation_never_writes_or_tests(payload):
    with (
        patch.object(
            coding, "check_permission", return_value=SimpleNamespace(level=PermissionLevel.ALLOW)
        ),
        patch("selva_workers.inference.get_model_router") as router,
        patch("selva_workers.inference.call_llm", AsyncMock(return_value=payload)),
        patch("selva_workers.prompts.build_implement_prompt", return_value=""),
        patch.object(coding, "skill_context", return_value=""),
        patch.object(coding, "_write_files_to_worktree") as write,
    ):
        if payload is None:
            router.side_effect = RuntimeError("unavailable")
        result = unwrap(coding.implement)(_state())
    write.assert_not_called()
    assert result["status"] == "error"
    assert coding._route_after_implement(result) == END
    assert coding._route_after_implement({"status": "blocked"}) == END
