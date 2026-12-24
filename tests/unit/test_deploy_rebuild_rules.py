"""A change to a package rebuilds every service whose image ships it.

``deploy.yml`` builds only the services whose files changed. A package missing
from a service's rule merges green and never reaches production, so these run
the workflow's own detection step with a stand-in ``git``.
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
_SERVICES = {entry["service"] for entry in _JOBS["build"]["strategy"]["matrix"]["include"]}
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


def _shipped() -> dict[str, set[str]]:
    """Package folder -> the services whose image ships it."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    shipped: dict[str, set[str]] = {}
    for member in pyproject["tool"]["uv"]["workspace"]["members"]:
        if member.startswith("packages/"):
            shipped[member.removeprefix("packages/")] = _SERVICES - _NODE_SERVICES
    for service in _NODE_SERVICES:
        for package in _node_packages(service):
            shipped.setdefault(package, set()).add(service)
    return shipped


def _rebuilt(tmp_path: Path, *changed: str) -> set[str]:
    """The services the detection step would rebuild for a commit's files."""
    step = next(s for s in _JOBS["detect-changes"]["steps"] if s.get("id") == "changes")
    fake_git = tmp_path / "git"
    fake_git.write_text("#!/bin/sh\ncat <<'FILES'\n" + "\n".join(changed) + "\nFILES\n")
    fake_git.chmod(0o755)
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", re.sub(r"\$\{\{.*?\}\}", "", step["run"])],
        cwd=ROOT,
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "GITHUB_OUTPUT": str(output)},
        check=True,
        timeout=30,
    )
    answers = dict(line.split("=") for line in output.read_text().splitlines())
    assert set(answers) == _SERVICES
    return {service for service, answer in answers.items() if answer == "true"}


@pytest.mark.parametrize(("package", "services"), sorted(_shipped().items()))
def test_a_package_change_rebuilds_every_service_that_ships_it(
    tmp_path: Path, package: str, services: set[str]
) -> None:
    missed = services - _rebuilt(tmp_path, f"packages/{package}/src/changed")
    assert missed == set(), f"add packages/{package} to their rule in deploy.yml: {missed}"


@pytest.mark.parametrize("service", sorted(_SERVICES))
def test_a_service_rebuilds_for_its_own_files(tmp_path: Path, service: str) -> None:
    assert service in _rebuilt(tmp_path, f"apps/{service}/changed")


def test_a_change_no_image_ships_rebuilds_nothing(tmp_path: Path) -> None:
    changed = ("docs/RUNBOOK.md", ".github/workflows/deploy.yml", "tests/unit/test_x.py")
    assert _rebuilt(tmp_path, *changed) == set()
