"""Git operations tool with worktree isolation and approval gates."""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .bash_tool import BashResult, BashTool

logger = logging.getLogger(__name__)


class _WorkerPublication(Protocol):
    """A single immutable, dedicated worker session. Never supplied by a task."""

    principal_kind: str

    def verified_for(self, path: str, branch: str, identity: tuple[str, str]) -> bool:
        """Attest the operator-pinned principal, host, project and exact task target."""
        ...

    async def push(self) -> BashResult: ...

    async def create_pr(self, title: str, body: str) -> BashResult: ...


def _worker_publication() -> _WorkerPublication | None:
    # No approved integration presently attests a dedicated worker and target.
    # Settings, a raw token and operator Git defaults are not such an attestation.
    return None


@dataclass(frozen=True)
class _Binding:
    worker: _WorkerPublication
    path: str
    branch: str
    identity: tuple[str, str]

    def current(self) -> bool:
        return (
            self.worker.principal_kind == "worker"
            and self.worker.verified_for(self.path, self.branch, self.identity) is True
        )


def _held() -> BashResult:
    return BashResult("git", "", "Dedicated worker Git integration unavailable.", 1)


@dataclass
class GitTool:
    """The coding graph owns human approval. A local checkout grants no publication rights."""

    bash: BashTool

    def __init__(self, allowed_cwd: str | None = None, timeout_seconds: int = 120) -> None:
        self.bash = BashTool(allowed_cwd=allowed_cwd, timeout_seconds=timeout_seconds)
        self._pushed: tuple[str, str] | None = None
        self._approved: _Binding | None = None
        self._committed: _Binding | None = None
        self._for_pr: _Binding | None = None

    def prepare_publication(
        self, repo_path: str, branch: str, identity: tuple[str, str], *, approved: bool
    ) -> bool:
        """Bind the explicit human decision to one checkout and verified worker."""
        self._approved = self._committed = self._for_pr = None
        self._pushed = None
        if approved is not True or not repo_path or not branch:
            return False
        worker = _worker_publication()
        if worker is None:
            return False
        target = _Binding(worker, repo_path, branch, identity)
        if not target.current():
            return False
        self._approved = target
        return True

    async def clone(self, repo_url: str, target_dir: str) -> BashResult:
        """Clone a repository to *target_dir*."""
        return await self.bash.execute(f"git clone {repo_url} {target_dir}")

    async def checkout_branch(self, repo_path: str, branch_name: str) -> BashResult:
        """Check out (or create) a branch in *repo_path*."""
        result = await self.bash.execute(f"git -C {repo_path} checkout -B {branch_name}")
        if not result.success:
            logger.warning("Branch checkout failed: %s", result.stderr)
        return result

    async def commit(
        self,
        repo_path: str,
        message: str,
        *,
        identity: tuple[str, str] | None = None,
    ) -> BashResult:
        """Use the approved identity for this commit process only."""
        target, self._approved = self._approved, None
        self._committed = self._for_pr = None
        self._pushed = None
        if identity is None:
            return _held()
        name, email = identity
        if any(
            not isinstance(value, str) or not value.strip() or any(c in value for c in "\r\n\0<>")
            for value in (name, email)
        ):
            raise ValueError("Invalid Git commit identity")
        if (
            target is None
            or target.path != repo_path
            or target.identity != identity
            or not target.current()
        ):
            return _held()
        env = {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }

        stage_result = await self.bash.execute(shlex.join(["git", "-C", repo_path, "add", "-A"]))
        if not stage_result.success:
            return stage_result
        if not target.current():
            return _held()

        result = await self.bash.execute(
            shlex.join(["git", "-C", repo_path, "commit", "-m", message]), env=env
        )
        if result.success:
            self._committed = target
        return result

    async def push(self, repo_path: str, branch_name: str) -> BashResult:
        """Consume one confirmed commit. A failed or uncertain push is never retried."""
        target, self._committed = self._committed, None
        self._pushed = None
        self._for_pr = None
        if (
            target is None
            or target.path != repo_path
            or target.branch != branch_name
            or not target.current()
        ):
            return _held()
        result = await target.worker.push()
        if result.success and branch_name.startswith("selva/task-"):
            self._pushed = (repo_path, branch_name)
            self._for_pr = target
        return result

    async def create_pr(self, repo_path: str, branch: str, title: str, body: str) -> BashResult:
        """Only the worker that acknowledged this exact push may open the PR."""
        target, self._for_pr = self._for_pr, None
        if target is None or self._pushed != (repo_path, branch) or not target.current():
            return _held()
        return await target.worker.create_pr(title, body)

    async def create_worktree(self, repo_path: str, branch_name: str) -> str:
        """Create an isolated Git worktree for agent work.

        The worktree is placed in a ``_worktrees/`` sibling directory to
        keep the main repo clean.

        Args:
            repo_path: Path to the main repository.
            branch_name: Branch to check out in the new worktree.

        Returns:
            Absolute path to the created worktree directory.
        """
        repo = Path(repo_path).resolve(strict=True)
        root = repo.parent / "_worktrees"
        if not (repo / ".git").exists() or root.is_symlink():
            raise RuntimeError("Cannot reserve an isolated worktree")
        root.mkdir(exist_ok=True)

        # Atomically claim the old location. A linked checkout lives in a
        # previously absent child, so even an empty reservation blocks reuse.
        reservation = root / branch_name.replace("/", "_").replace(" ", "_")
        reservation.mkdir(exist_ok=False)
        wt = reservation / "checkout"
        result = await self.bash.execute(
            shlex.join(
                ["git", "-C", str(repo), "worktree", "add", "-b", branch_name, "--", str(wt)]
            )
        )
        if not result.success or not (wt / ".git").is_file():
            raise RuntimeError("Worktree creation not confirmed")
        return str(wt)

    async def cleanup_worktree(self, worktree_path: str) -> BashResult:
        """Release only this instance's clean, synchronized, acknowledged checkout.

        Consume the acknowledgement once, even if a check or removal fails.
        Keep the parent reservation to prevent reuse by a duplicate task.
        """
        pushed, self._pushed = self._pushed, None
        retained = BashResult("git worktree remove", "", "Worktree retained for review", 1)
        if not pushed or pushed[0] != worktree_path:
            return retained
        branch = pushed[1]
        wt = Path(worktree_path)
        if (
            not wt.is_absolute()
            or wt.name != "checkout"
            or wt.parent.name != branch.replace("/", "_").replace(" ", "_")
            or wt.parent.parent.name != "_worktrees"
            or wt.resolve() != wt
            or not (wt / ".git").is_file()
        ):
            return retained

        # Require a linked checkout owned by a sibling repository. Never run
        # removal against the worker process's unrelated current directory.
        git = ["git", "--no-optional-locks", "-C", str(wt)]
        paths = await self.bash.execute(
            shlex.join(
                [*git, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"]
            )
        )
        lines = paths.stdout.splitlines()
        if not paths.success or paths.stderr or len(lines) != 2 or lines[0] != worktree_path:
            return retained
        common = Path(lines[1])
        if (
            common.name != ".git"
            or common.parent.parent != wt.parent.parent.parent
            or common.resolve() != common
            or not common.is_dir()
        ):
            return retained

        # Require the full clean branch report, including ignored files.
        # Missing upstream counts, extra records or a warning all retain work.
        status = await self.bash.execute(
            shlex.join(
                [
                    *git,
                    "status",
                    "--porcelain=v2",
                    "--branch",
                    "--ahead-behind",
                    "--untracked-files=all",
                    "--ignored=matching",
                    "--ignore-submodules=none",
                ]
            )
        )
        lines = status.stdout.splitlines()
        if (
            not status.success
            or status.stderr
            or len(lines) != 4
            or not re.fullmatch(r"# branch\.oid (?:[0-9a-f]{40}|[0-9a-f]{64})", lines[0])
            or lines[1:]
            != [
                f"# branch.head {branch}",
                f"# branch.upstream origin/{branch}",
                "# branch.ab +0 -0",
            ]
        ):
            return retained

        # Let Git refuse locked, dirty or otherwise unsafe removal. No fallback.
        return await self.bash.execute(
            shlex.join(["git", "-C", str(common.parent), "worktree", "remove", "--", worktree_path])
        )
