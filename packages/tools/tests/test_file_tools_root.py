"""file_read and file_write are confined to the workspace root."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from selva_tools.base import ToolResult
from selva_tools.builtins.files import (
    FILE_TOOLS_ROOT_ENV,
    FileReadTool,
    FileWriteTool,
    file_tools_root,
)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv(FILE_TOOLS_ROOT_ENV, str(workspace))
    return workspace.resolve()


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    other = tmp_path / "outside"
    other.mkdir()
    secret = other / "data.txt"
    secret.write_text("outside-content")
    return other.resolve()


def _refused(result: ToolResult) -> bool:
    return not result.success and "outside the workspace root" in (result.error or "")


class TestInsideRoot:
    @pytest.mark.asyncio
    async def test_write_then_read_absolute(self, root: Path) -> None:
        target = root / "sub" / "note.txt"
        written = await FileWriteTool().execute(path=str(target), content="hello")
        assert written.success, written.error
        assert target.read_text() == "hello"

        read = await FileReadTool().execute(path=str(target))
        assert read.success, read.error
        assert read.output == "hello"

    @pytest.mark.asyncio
    async def test_relative_path_is_taken_from_root(self, root: Path) -> None:
        written = await FileWriteTool().execute(path="rel/note.txt", content="rel")
        assert written.success, written.error
        assert (root / "rel" / "note.txt").read_text() == "rel"

        read = await FileReadTool().execute(path="rel/note.txt")
        assert read.output == "rel"

    @pytest.mark.asyncio
    async def test_append_stays_supported(self, root: Path) -> None:
        target = root / "log.txt"
        target.write_text("a")
        result = await FileWriteTool().execute(path=str(target), content="b", append=True)
        assert result.success, result.error

    @pytest.mark.asyncio
    async def test_symlink_inside_root_is_allowed(self, root: Path) -> None:
        (root / "real.txt").write_text("inside")
        (root / "link.txt").symlink_to(root / "real.txt")
        result = await FileReadTool().execute(path=str(root / "link.txt"))
        assert result.success
        assert result.output == "inside"


class TestOutsideRoot:
    @pytest.mark.asyncio
    async def test_dotdot_escape_refused(self, root: Path, outside: Path) -> None:
        escape = str(root / ".." / "outside" / "data.txt")
        assert _refused(await FileReadTool().execute(path=escape))
        assert _refused(await FileReadTool().execute(path="../outside/data.txt"))
        assert _refused(await FileWriteTool().execute(path="../outside/new.txt", content="x"))
        assert not (outside / "new.txt").exists()

    @pytest.mark.asyncio
    async def test_absolute_path_outside_refused(self, root: Path, outside: Path) -> None:
        assert _refused(await FileReadTool().execute(path=str(outside / "data.txt")))
        assert _refused(
            await FileWriteTool().execute(path=str(outside / "data.txt"), content="changed")
        )
        assert (outside / "data.txt").read_text() == "outside-content"

    @pytest.mark.asyncio
    async def test_symlinked_file_pointing_outside_refused(self, root: Path, outside: Path) -> None:
        (root / "escape.txt").symlink_to(outside / "data.txt")
        assert _refused(await FileReadTool().execute(path=str(root / "escape.txt")))
        assert _refused(await FileWriteTool().execute(path="escape.txt", content="changed"))
        assert (outside / "data.txt").read_text() == "outside-content"

    @pytest.mark.asyncio
    async def test_symlinked_directory_pointing_outside_refused(
        self, root: Path, outside: Path
    ) -> None:
        (root / "linkdir").symlink_to(outside, target_is_directory=True)
        assert _refused(await FileReadTool().execute(path="linkdir/data.txt"))
        assert _refused(await FileWriteTool().execute(path="linkdir/new.txt", content="x"))
        assert not (outside / "new.txt").exists()

    @pytest.mark.asyncio
    async def test_empty_path_is_an_error(self, root: Path) -> None:
        result = await FileReadTool().execute(path="")
        assert not result.success


class TestRootSetting:
    def test_default_root_is_system_temp_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(FILE_TOOLS_ROOT_ENV, raising=False)
        assert file_tools_root() == Path(tempfile.gettempdir()).resolve()

    @pytest.mark.asyncio
    async def test_filesystem_root_is_not_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(FILE_TOOLS_ROOT_ENV, "/")
        result = await FileReadTool().execute(path="/etc/hosts")
        assert not result.success
        assert FILE_TOOLS_ROOT_ENV in (result.error or "")
