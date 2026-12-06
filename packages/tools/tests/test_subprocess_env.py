"""Tool child processes run with an explicit environment.

Every test plants a marker variable in the parent's environment and checks
that a real child process does not see it, while the allowlisted ``PATH``
and any explicitly passed variable do arrive.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from selva_tools.subprocess_env import (
    INHERITED_ENV_VARS,
    SENSITIVE_ENV_NAME_PATTERNS,
    SensitiveEnvError,
    build_subprocess_env,
    is_sensitive_env_name,
    tool_home,
)

MARKER_NAME = "EXAMPLE_API_KEY"
MARKER_VALUE = "marker-value-5c1e"

# Names a child interpreter or the OS may add to its own environment after
# start-up (for example Python's C-locale coercion sets LC_CTYPE). They are
# not inherited from the parent.
_SELF_ADDED = {"LC_CTYPE", "__CF_USER_TEXT_ENCODING", "PWD", "SHLVL", "_"}


@pytest.fixture(autouse=True)
def _marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MARKER_NAME, MARKER_VALUE)


@pytest.fixture
def dump_env_script(tmp_path: Path) -> Path:
    """A Python script that prints its environment as JSON."""
    script = tmp_path / "dump_env.py"
    script.write_text("import json, os\nprint(json.dumps(dict(os.environ)))\n")
    return script


@pytest.fixture
def env_to_file(tmp_path: Path) -> tuple[Path, Path]:
    """An executable that appends its environment to a file and exits 0."""
    out = tmp_path / "child-env.txt"
    exe = tmp_path / "fake-exe"
    exe.write_text(f'#!/bin/sh\nenv >> "{out}"\n')
    exe.chmod(0o755)
    return exe, out


def _assert_clean(
    child_env: dict[str, str], *, extra: frozenset[str] | set[str] = frozenset()
) -> None:
    assert MARKER_NAME not in child_env
    assert MARKER_VALUE not in child_env.values()
    assert child_env.get("PATH")
    assert child_env["HOME"] != os.path.expanduser("~")
    allowed = {*INHERITED_ENV_VARS, "HOME", *extra, *_SELF_ADDED}
    assert set(child_env) <= allowed, set(child_env) - allowed


def _parse_env_lines(text: str) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in text.splitlines():
        name, sep, value = line.partition("=")
        if sep:
            env[name] = value
    return env


# -- the helper ---------------------------------------------------------------


class TestBuildSubprocessEnv:
    def test_starts_from_allowlist_not_parent(self) -> None:
        env = build_subprocess_env()
        _assert_clean(env)
        assert env["PATH"] == os.environ["PATH"]
        assert env["HOME"] == tool_home()
        assert Path(env["HOME"]).is_dir()

    def test_default_path_when_parent_has_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PATH")
        assert build_subprocess_env()["PATH"] == "/usr/local/bin:/usr/bin:/bin"

    def test_explicit_variable_is_added(self) -> None:
        env = build_subprocess_env({"EXAMPLE_SETTING": "visible"})
        assert env["EXAMPLE_SETTING"] == "visible"
        _assert_clean(env, extra={"EXAMPLE_SETTING"})

    @pytest.mark.parametrize(
        "name",
        [
            "EXAMPLE_API_KEY",
            "EXAMPLE_TOKEN",
            "EXAMPLE_API_TOKEN",
            "EXAMPLE_SECRET",
            "EXAMPLE_PASSWORD",
            "DATABASE_URL",
            "REDIS_URL",
            "EXAMPLE_DSN",
            "example_token",
        ],
    )
    def test_credential_like_name_needs_allow_sensitive(self, name: str) -> None:
        assert is_sensitive_env_name(name)
        with pytest.raises(SensitiveEnvError) as exc_info:
            build_subprocess_env({name: "example-credential-value"})
        assert name in str(exc_info.value)
        assert "example-credential-value" not in str(exc_info.value)

        env = build_subprocess_env({name: "example-credential-value"}, allow_sensitive=True)
        assert env[name] == "example-credential-value"

    @pytest.mark.parametrize("name", ["EXAMPLE_SETTING", "KEYBOARD", "TOKENIZER", "SECRET_VAR"])
    def test_ordinary_names_are_not_sensitive(self, name: str) -> None:
        assert not is_sensitive_env_name(name)

    def test_patterns_live_in_one_constant(self) -> None:
        assert "*_KEY" in SENSITIVE_ENV_NAME_PATTERNS
        assert "DATABASE_URL" in SENSITIVE_ENV_NAME_PATTERNS

    def test_tool_home_is_recreated_when_removed(self) -> None:
        first = tool_home()
        os.rmdir(first)
        second = tool_home()
        assert Path(second).is_dir()


# -- ToolSandbox and the tools built on it -------------------------------------


class TestToolSandbox:
    @pytest.mark.asyncio
    async def test_child_does_not_inherit_parent_env(self, dump_env_script: Path) -> None:
        from selva_tools.sandbox import ToolSandbox

        result = await ToolSandbox().run_command([sys.executable, str(dump_env_script)])
        assert result["success"], result["stderr"]
        assert MARKER_VALUE not in result["stdout"]
        _assert_clean(json.loads(result["stdout"]))

    @pytest.mark.asyncio
    async def test_explicit_variable_arrives(self, dump_env_script: Path) -> None:
        from selva_tools.sandbox import ToolSandbox

        result = await ToolSandbox().run_command(
            [sys.executable, str(dump_env_script)], env={"EXAMPLE_SETTING": "visible"}
        )
        child_env = json.loads(result["stdout"])
        assert child_env["EXAMPLE_SETTING"] == "visible"
        _assert_clean(child_env, extra={"EXAMPLE_SETTING"})

    @pytest.mark.asyncio
    async def test_credential_like_variable_refused_then_allowed(
        self, dump_env_script: Path
    ) -> None:
        from selva_tools.sandbox import ToolSandbox

        cmd = [sys.executable, str(dump_env_script)]
        refused = await ToolSandbox().run_command(cmd, env={"EXAMPLE_TOKEN": "t"})
        assert not refused["success"]
        assert "allow_sensitive" in refused["stderr"]
        assert refused["stdout"] == ""

        allowed = await ToolSandbox().run_command(
            cmd, env={"EXAMPLE_TOKEN": "t"}, allow_sensitive=True
        )
        assert allowed["success"]
        assert json.loads(allowed["stdout"])["EXAMPLE_TOKEN"] == "t"

    @pytest.mark.asyncio
    async def test_bash_exec_tool(self, dump_env_script: Path) -> None:
        from selva_tools.builtins.code import BashExecTool

        result = await BashExecTool().execute(command=f"{sys.executable} {dump_env_script}")
        assert result.success, result.error
        _assert_clean(json.loads(result.output))

    @pytest.mark.asyncio
    async def test_python_exec_tool(self) -> None:
        from selva_tools.builtins.code import PythonExecTool

        result = await PythonExecTool().execute(
            code="import json, os\nprint(json.dumps(dict(os.environ)))"
        )
        assert result.success, result.error
        _assert_clean(json.loads(result.output))

    @pytest.mark.asyncio
    async def test_package_install_tool(
        self, monkeypatch: pytest.MonkeyPatch, env_to_file: tuple[Path, Path]
    ) -> None:
        from selva_tools.builtins.environment import PackageInstallTool

        exe, out = env_to_file
        monkeypatch.setattr(sys, "executable", str(exe))  # stands in for pip; no network
        result = await PackageInstallTool().execute(package="example-package")
        assert result.success, result.error
        _assert_clean(_parse_env_lines(out.read_text()))


# -- execute_code ---------------------------------------------------------------


class TestExecuteCode:
    @pytest.mark.asyncio
    async def test_snippet_does_not_inherit_parent_env(self) -> None:
        from selva_tools.execute_code import ExecuteCodeTool

        result = await ExecuteCodeTool().execute(
            code="import json, os\nprint(json.dumps(dict(os.environ)))", language="python"
        )
        assert result.success, result.error
        _assert_clean(json.loads(result.output))

    @pytest.mark.asyncio
    async def test_dependency_install_and_run_do_not_inherit(
        self, monkeypatch: pytest.MonkeyPatch, env_to_file: tuple[Path, Path]
    ) -> None:
        from selva_tools.execute_code import ExecuteCodeTool

        exe, out = env_to_file
        # Both the pip step and the interpreter use sys.executable; no network.
        monkeypatch.setattr(sys, "executable", str(exe))
        result = await ExecuteCodeTool().execute(
            code="print('x')", language="python", install_deps=["example-package"]
        )
        assert result.success, result.error
        text = out.read_text()
        assert text.count("PATH=") >= 2  # two children ran
        assert MARKER_NAME not in text
        assert MARKER_VALUE not in text


# -- background processes -------------------------------------------------------


class TestProcessRegistry:
    @pytest.mark.asyncio
    async def test_background_process_does_not_inherit(self, tmp_path: Path) -> None:
        from selva_tools import process_registry
        from selva_tools.process_registry import StartBackgroundProcessTool

        out = tmp_path / "bg-env.json"
        script = tmp_path / "bg_dump.py"
        script.write_text(
            "import json, os, sys\nopen(sys.argv[1], 'w').write(json.dumps(dict(os.environ)))\n"
        )
        result = await StartBackgroundProcessTool().execute(
            command=f"{sys.executable} {script} {out}", name="example-env-dump"
        )
        assert result.success, result.error
        proc = process_registry._PROCESSES.pop("example-env-dump")["proc"]
        assert proc.wait(timeout=20) == 0
        _assert_clean(json.loads(out.read_text()))


# -- other direct call sites ----------------------------------------------------


class TestOtherCallSites:
    @pytest.mark.asyncio
    async def test_kustomize_build(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env_to_file: tuple[Path, Path]
    ) -> None:
        from selva_tools.builtins import kustomize

        exe, out = env_to_file
        monkeypatch.setattr(kustomize, "_find_kustomize", lambda: str(exe))
        result = await kustomize.KustomizeBuildTool().execute(path=str(tmp_path))
        assert result.success, result.error
        _assert_clean(_parse_env_lines(out.read_text()))

    @pytest.mark.asyncio
    async def test_meta_harness_cli(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        from selva_tools.builtins import meta_harness

        fake_python = tmp_path / "fake-python"
        fake_python.write_text("#!/bin/sh\nenv\n")
        fake_python.chmod(0o755)
        monkeypatch.setenv("META_HARNESS_DIR", str(tmp_path))
        monkeypatch.setenv("META_HARNESS_PYTHON", str(fake_python))
        monkeypatch.delenv("META_HARNESS_DIR_ALLOWLIST", raising=False)

        rc, stdout, _ = await meta_harness._run_cli(["estimate"])
        assert rc == 0
        child_env = _parse_env_lines(stdout)
        assert child_env["PYTHONPATH"] == str(tmp_path.resolve() / "src")
        _assert_clean(child_env, extra={"PYTHONPATH"})

    def test_mcp_stdio_transport_env(self) -> None:
        from selva_tools.mcp.client import StdioMcpTransport

        transport = StdioMcpTransport(["python3"], env={"EXAMPLE_SETTING": "visible"})
        assert transport._env["EXAMPLE_SETTING"] == "visible"
        _assert_clean(transport._env, extra={"EXAMPLE_SETTING"})

        with pytest.raises(SensitiveEnvError):
            StdioMcpTransport(["python3"], env={"EXAMPLE_TOKEN": "t"})
        allowed = StdioMcpTransport(["python3"], env={"EXAMPLE_TOKEN": "t"}, allow_sensitive=True)
        assert allowed._env["EXAMPLE_TOKEN"] == "t"

    @pytest.mark.asyncio
    async def test_npm_secret_update_passes_only_gh_credential(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from selva_tools.builtins import npm_registry

        monkeypatch.setenv("GH_TOKEN", "example-gh-credential")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        captured: list[dict[str, Any]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            captured.append(kwargs)

            class _Done:
                returncode = 0
                stderr = ""

            return _Done()

        with patch.object(npm_registry.subprocess, "run", fake_run):
            result = await npm_registry.NpmUpdateGitHubSecretsTool().execute(
                token="example-npm-credential", repos=["example-repo"]
            )
        assert result.success
        env = captured[0]["env"]
        assert env["GH_TOKEN"] == "example-gh-credential"
        _assert_clean(env, extra={"GH_TOKEN"})

    @pytest.mark.asyncio
    async def test_git_create_pr_passes_only_gh_credential(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from selva_tools.builtins.git import GitCreatePRTool

        monkeypatch.setenv("GITHUB_TOKEN", "example-gh-credential")
        monkeypatch.delenv("GH_TOKEN", raising=False)
        calls: list[dict[str, Any]] = []

        async def fake_run(self: Any, command: Any, **kwargs: Any) -> dict[str, Any]:
            calls.append(kwargs)
            stdout = "feat/x\n" if len(calls) == 1 else "https://example.test/pull/1\n"
            return {"stdout": stdout, "stderr": "", "return_code": 0, "success": True}

        with patch("selva_tools.sandbox.ToolSandbox.run_command", new=fake_run):
            result = await GitCreatePRTool().execute(
                title="feat: x", body="b", repo_path=str(tmp_path)
            )
        assert result.success, result.error
        gh_call = calls[-1]
        assert gh_call["env"] == {"GITHUB_TOKEN": "example-gh-credential"}
        assert gh_call["allow_sensitive"] is True
