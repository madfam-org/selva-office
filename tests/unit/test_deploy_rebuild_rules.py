"""A change rebuilds every service whose image ships it.

``deploy.yml`` builds only the services whose files changed. A package or file
missing from a service's rule merges green and never reaches production, and so
does a change whose deploy was cancelled, so these run the workflow's own
detection step with a stand-in ``gh`` (and, for the rules, a stand-in ``git``).
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())["jobs"]
_DOCKERFILES = {
    entry["service"]: entry["dockerfile"]
    for entry in _JOBS["build"]["strategy"]["matrix"]["include"]
}
_SERVICES = set(_DOCKERFILES)
_NODE_SERVICES = {s for s in _SERVICES if (ROOT / "apps" / s / "package.json").exists()}


def _node_packages(service: str) -> set[str]:
    """The workspace packages a Node service depends on, directly or not."""
    manifests = {p.parent: json.loads(p.read_text()) for p in ROOT.glob("packages/*/package.json")}
    by_name = {manifest["name"]: path for path, manifest in manifests.items()}
    found: set[str] = set()
    queue = [json.loads((ROOT / "apps" / service / "package.json").read_text())]
    while queue:
        manifest = queue.pop()
        for name in {**manifest.get("dependencies", {}), **manifest.get("devDependencies", {})}:
            path = by_name.get(name)
            if path is not None and path.name not in found:
                found.add(path.name)
                queue.append(manifests[path])
    return found


def _copied(dockerfile: str) -> set[str]:
    """What a Dockerfile copies from the repository, ``packages/`` aside.

    Every image copies all of ``packages/`` but installs only some of them.
    """
    copied: set[str] = set()
    for line in (ROOT / dockerfile).read_text().splitlines():
        if line.startswith("COPY ") and "--from=" not in line:
            copied.update(word for word in line.split()[1:-1] if not word.startswith("--"))
    return copied - {"packages/"}


def _shipped() -> dict[str, set[str]]:
    """Changed path -> the services whose image ships it."""
    shipped: dict[str, set[str]] = {}
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    for member in pyproject["tool"]["uv"]["workspace"]["members"]:
        if member.startswith("packages/"):
            shipped[f"{member}/src/changed"] = _SERVICES - _NODE_SERVICES
    for service in _NODE_SERVICES:
        for package in _node_packages(service):
            shipped.setdefault(f"packages/{package}/src/changed", set()).add(service)
    for service, dockerfile in _DOCKERFILES.items():
        for source in {dockerfile, *_copied(dockerfile)}:
            path = f"{source}changed" if source.endswith("/") else source
            shipped.setdefault(path, set()).add(service)
    return shipped


def _detect(cwd: Path, commands: Path) -> set[str]:
    """The services the detection step would rebuild, run in ``cwd``."""
    step = next(s for s in _JOBS["detect-changes"]["steps"] if s.get("id") == "changes")
    output = commands / "output"
    output.unlink(missing_ok=True)
    subprocess.run(
        ["bash", "-e", "-c", re.sub(r"\$\{\{.*?\}\}", "", step["run"])],
        cwd=cwd,
        env={
            "PATH": f"{commands}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": "example/repo",
        },
        check=True,
        timeout=30,
    )
    answers = dict(line.split("=") for line in output.read_text().splitlines())
    assert set(answers) == _SERVICES
    return {service for service, answer in answers.items() if answer == "true"}


def _command(folder: Path, name: str, script: str) -> None:
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\n{script}\n")
    (folder / name).chmod(0o755)


def _rebuilt(tmp_path: Path, *changed: str) -> set[str]:
    """The services rebuilt when these files changed since the last deploy."""
    files = "\n".join(changed)
    _command(tmp_path, "gh", "echo deployed")
    _command(tmp_path, "git", f"[ \"$1\" = log ] || exit 0\ncat <<'FILES'\n{files}\nFILES")
    return _detect(ROOT, tmp_path)


class _History:
    """A small repository, and what GitHub lists as its finished deploys."""

    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "repo"
        self.commands = tmp_path / "commands"
        self.repo.mkdir()
        self._git("init", "-q")
        self.commit("pyproject.toml", (ROOT / "pyproject.toml").read_text())

    def _git(self, *args: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        command = ["git", *identity, "-c", "commit.gpgsign=false", *args]
        done = subprocess.run(command, cwd=self.repo, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, path: str, content: str) -> str:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        self._git("add", path)
        self._git("commit", "-q", "--no-verify", "-m", path)
        return self._git("rev-parse", "HEAD")

    def checkout(self, sha: str) -> None:
        self._git("checkout", "-q", sha)

    def rebuilt(self, *deployed: str) -> set[str]:
        """The services rebuilt at HEAD, given the finished deploys, newest first."""
        listed = "\n".join(f"echo {sha}" for sha in deployed)
        _command(self.commands, "gh", listed or 'echo \'{"message": "error"}\'; exit 1')
        return _detect(self.repo, self.commands)


@pytest.mark.parametrize(("path", "services"), sorted(_shipped().items()))
def test_a_change_rebuilds_every_service_that_ships_it(
    tmp_path: Path, path: str, services: set[str]
) -> None:
    missed = services - _rebuilt(tmp_path, path)
    assert missed == set(), f"add {path} to their rule in deploy.yml: {missed}"


def test_a_change_no_image_ships_rebuilds_nothing(tmp_path: Path) -> None:
    changed = ("docs/RUNBOOK.md", ".github/workflows/deploy.yml", "tests/unit/test_x.py")
    assert _rebuilt(tmp_path, *changed) == set()


def test_a_cancelled_deploys_change_goes_out_with_the_next_one(tmp_path: Path) -> None:
    history = _History(tmp_path)
    deployed = history.commit("docs/a.md", "1")
    history.commit("apps/admin/page.tsx", "cancelled in the queue")
    history.commit("apps/gateway/index.ts", "1")
    assert history.rebuilt(deployed) == {"admin", "gateway"}


def test_a_change_reverted_after_a_failed_deploy_is_rebuilt(tmp_path: Path) -> None:
    history = _History(tmp_path)
    deployed = history.commit("apps/admin/page.tsx", "good")
    history.commit("apps/admin/page.tsx", "bad, may be live from the run that failed")
    history.commit("apps/admin/page.tsx", "good")
    assert history.rebuilt(deployed) == {"admin"}


def test_a_deployed_change_is_not_rebuilt(tmp_path: Path) -> None:
    history = _History(tmp_path)
    older = history.commit("docs/a.md", "1")
    deployed = history.commit("apps/admin/page.tsx", "1")
    assert history.rebuilt(deployed, older) == set()
    history.commit("docs/a.md", "2")
    assert history.rebuilt(deployed, older) == set()


def test_an_older_commit_run_again_ignores_newer_deploys(tmp_path: Path) -> None:
    history = _History(tmp_path)
    older = history.commit("docs/a.md", "1")
    again = history.commit("apps/admin/page.tsx", "1")
    newer = history.commit("apps/gateway/index.ts", "1")
    history.checkout(again)
    assert history.rebuilt(newer, older) == {"admin"}


def test_everything_is_rebuilt_when_the_last_deploy_is_unknown(tmp_path: Path) -> None:
    history = _History(tmp_path)
    history.commit("docs/a.md", "1")
    assert history.rebuilt() == _SERVICES
