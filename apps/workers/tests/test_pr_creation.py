"""Tests for PR creation after push (Gap B)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from selva_workers.tools.bash_tool import BashResult

_OK = BashResult("tool", "", "", 0)
_PASSED = {
    "source": "pytest",
    "iteration": 1,
    "passed": True,
    "return_code": 0,
    "timed_out": False,
}


class TestPrCreationAfterPush:
    """_create_pr_after_push is called in push_gate on successful push."""

    def test_pr_created_on_successful_push(self) -> None:
        from selva_workers.graphs.coding import push_gate

        mock_git = MagicMock()
        mock_git.prepare_publication.return_value = True
        mock_git.commit = AsyncMock(return_value=_OK)
        mock_git.push = AsyncMock(return_value=_OK)
        mock_git.create_pr = AsyncMock(return_value=_OK)
        mock_git.cleanup_worktree = AsyncMock(return_value=_OK)

        mock_settings = MagicMock()
        mock_settings.git_author_name = "selva-bot"
        mock_settings.git_author_email = "bot@selva.town"

        with (
            patch("selva_workers.graphs.coding.interrupt", return_value={"approved": True}),
            patch("selva_workers.tools.git_tool.GitTool", return_value=mock_git),
            patch("selva_workers.config.get_settings", return_value=mock_settings),
        ):
            result = push_gate(
                {
                    "iteration": 1,
                    "status": "reviewed",
                    "test_results": _PASSED,
                    "messages": [],
                    "code_changes": [{"iteration": 1, "files_modified": ["src/main.py"]}],
                    "worktree_path": "/tmp/worktrees/task-t1",
                    "task_id": "t1",
                    "description": "Add feature X",
                    "branch_name": "selva/task-t1",
                }
            )

        assert result["status"] == "pushed"
        mock_git.create_pr.assert_called_once()

    def test_pr_not_created_on_push_failure(self) -> None:
        from selva_workers.graphs.coding import push_gate

        mock_git = MagicMock()
        mock_git.prepare_publication.return_value = True
        mock_git.commit = AsyncMock(return_value=_OK)
        mock_git.push = AsyncMock(
            return_value=MagicMock(return_code=1, stderr="rejected"),
        )
        mock_git.create_pr = AsyncMock()
        mock_git.cleanup_worktree = AsyncMock(return_value=_OK)

        mock_settings = MagicMock()
        mock_settings.git_author_name = "selva-bot"
        mock_settings.git_author_email = "bot@selva.town"

        with (
            patch("selva_workers.graphs.coding.interrupt", return_value={"approved": True}),
            patch("selva_workers.tools.git_tool.GitTool", return_value=mock_git),
            patch("selva_workers.config.get_settings", return_value=mock_settings),
        ):
            result = push_gate(
                {
                    "iteration": 1,
                    "status": "reviewed",
                    "test_results": _PASSED,
                    "messages": [],
                    "code_changes": [{"iteration": 1}],
                    "worktree_path": "/tmp/worktrees/task-t1",
                    "task_id": "t1",
                    "branch_name": "selva/task-t1",
                }
            )

        assert result["status"] == "error"
        assert result["worktree_path"] == "/tmp/worktrees/task-t1"
        mock_git.cleanup_worktree.assert_not_called()
        mock_git.create_pr.assert_not_called()

    def test_pr_failure_does_not_block_task(self) -> None:
        from selva_workers.graphs.coding import push_gate

        mock_git = MagicMock()
        mock_git.prepare_publication.return_value = True
        mock_git.commit = AsyncMock(return_value=_OK)
        mock_git.push = AsyncMock(return_value=_OK)
        mock_git.create_pr = AsyncMock(
            return_value=MagicMock(return_code=1, stdout="", stderr="gh: error"),
        )
        mock_git.cleanup_worktree = AsyncMock(return_value=_OK)

        mock_settings = MagicMock()
        mock_settings.git_author_name = "selva-bot"
        mock_settings.git_author_email = "bot@selva.town"

        with (
            patch("selva_workers.graphs.coding.interrupt", return_value={"approved": True}),
            patch("selva_workers.tools.git_tool.GitTool", return_value=mock_git),
            patch("selva_workers.config.get_settings", return_value=mock_settings),
        ):
            result = push_gate(
                {
                    "iteration": 1,
                    "status": "reviewed",
                    "test_results": _PASSED,
                    "messages": [],
                    "code_changes": [{"iteration": 1}],
                    "worktree_path": "/tmp/worktrees/task-t1",
                    "task_id": "t1",
                    "description": "Add feature X",
                    "branch_name": "selva/task-t1",
                }
            )

        # Task should still succeed even if PR creation fails
        assert result["status"] == "pushed"
        assert result["worktree_path"] == "/tmp/worktrees/task-t1"
        mock_git.cleanup_worktree.assert_not_called()
