"""BashTool children run with an explicit environment, not the worker's."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from selva_workers.tools.bash_tool import BashTool

MARKER_NAME = "EXAMPLE_API_KEY"
MARKER_VALUE = "marker-value-9a4d"


@pytest.fixture(autouse=True)
def _marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MARKER_NAME, MARKER_VALUE)


@pytest.fixture
def dump_env_command(tmp_path: Path) -> str:
    script = tmp_path / "dump_env.py"
    script.write_text("import json, os\nprint(json.dumps(dict(os.environ)))\n")
    return f"{sys.executable} {script}"


@pytest.mark.asyncio
async def test_child_does_not_inherit_worker_env(dump_env_command: str) -> None:
    result = await BashTool(timeout_seconds=20).execute(dump_env_command)
    assert result.success, result.stderr
    assert MARKER_VALUE not in result.stdout
    child_env = json.loads(result.stdout)
    assert MARKER_NAME not in child_env
    assert child_env["PATH"]
    assert child_env["HOME"] != os.path.expanduser("~")


@pytest.mark.asyncio
async def test_env_command_output_has_no_marker() -> None:
    result = await BashTool(timeout_seconds=20).execute("env")
    assert result.success, result.stderr
    assert MARKER_NAME not in result.stdout
    assert MARKER_VALUE not in result.stdout
    assert "PATH=" in result.stdout


@pytest.mark.asyncio
async def test_explicit_variable_arrives(dump_env_command: str) -> None:
    result = await BashTool(timeout_seconds=20).execute(
        dump_env_command, env={"EXAMPLE_SETTING": "visible"}
    )
    assert result.success, result.stderr
    child_env = json.loads(result.stdout)
    assert child_env["EXAMPLE_SETTING"] == "visible"
    assert MARKER_NAME not in child_env
    assert "EXAMPLE_SETTING" not in os.environ


@pytest.mark.asyncio
async def test_credential_like_variable_refused_without_allow_sensitive(
    dump_env_command: str,
) -> None:
    refused = await BashTool(timeout_seconds=20).execute(
        dump_env_command, env={"EXAMPLE_TOKEN": "example-credential"}
    )
    assert refused.return_code == 126
    assert "allow_sensitive" in refused.stderr
    assert "example-credential" not in refused.stderr
    assert refused.stdout == ""

    allowed = await BashTool(timeout_seconds=20).execute(
        dump_env_command, env={"EXAMPLE_TOKEN": "example-credential"}, allow_sensitive=True
    )
    assert allowed.success, allowed.stderr
    assert json.loads(allowed.stdout)["EXAMPLE_TOKEN"] == "example-credential"


@pytest.mark.asyncio
async def test_runs_in_allowed_cwd(tmp_path: Path) -> None:
    result = await BashTool(allowed_cwd=str(tmp_path), timeout_seconds=20).execute(
        f"{sys.executable} -c 'print(__import__(\"os\").getcwd())'"
    )
    assert result.success, result.stderr
    assert Path(result.stdout.strip()).resolve() == tmp_path.resolve()
