import os

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.tools import files
from mcp_tool_server.tools.sandbox import Workspace

MAX = 1_000_000


class TestSandbox:
    @pytest.mark.parametrize(
        "path", ["../outside.txt", "src/../../outside.txt", "..", "../../../etc/passwd"]
    )
    def test_rejects_paths_outside_root(self, ws: Workspace, path: str) -> None:
        with pytest.raises(ToolError, match="escapes the workspace"):
            ws.resolve(path)

    def test_absolute_paths_are_relative_to_root(self, ws: Workspace) -> None:
        assert ws.resolve("/src/app.py") == ws.root / "src" / "app.py"

    def test_rejects_symlink_escape(self, ws: Workspace) -> None:
        os.symlink(ws.root.parent / "outside.txt", ws.root / "link.txt")
        with pytest.raises(ToolError, match="escapes the workspace"):
            ws.resolve("link.txt")

    def test_rejects_nul_byte(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="NUL"):
            ws.resolve("src/app.py\x00.txt")

    def test_missing_path(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="no such file"):
            ws.resolve("nope.txt")


class TestListFiles:
    def test_top_level(self, ws: Workspace) -> None:
        result = files.list_files(ws)
        names = [e.path for e in result.entries]
        assert names == ["README.md", "blob.bin", "data", "long.txt", "src"]
        assert ".hidden" not in names
        readme = result.entries[0]
        assert readme.type == "file" and readme.size and readme.size > 0

    def test_recursive_with_pattern(self, ws: Workspace) -> None:
        result = files.list_files(ws, pattern="*.py", recursive=True)
        assert [e.path for e in result.entries] == ["src/app.py", "src/util.py"]

    def test_include_hidden(self, ws: Workspace) -> None:
        result = files.list_files(ws, include_hidden=True)
        assert ".hidden" in [e.path for e in result.entries]

    def test_truncation(self, ws: Workspace) -> None:
        result = files.list_files(ws, max_entries=2)
        assert len(result.entries) == 2
        assert result.truncated

    def test_skips_symlinks_that_escape(self, ws: Workspace) -> None:
        os.symlink(ws.root.parent / "outside.txt", ws.root / "escape.txt")
        result = files.list_files(ws)
        assert "escape.txt" not in [e.path for e in result.entries]

    def test_not_a_directory(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="not a directory"):
            files.list_files(ws, "README.md")


class TestReadFile:
    def test_reads_whole_file(self, ws: Workspace) -> None:
        result = files.read_file(ws, "src/util.py", max_bytes=MAX)
        assert result.content == "def add(a, b):\n    return a + b"
        assert result.total_lines == 2
        assert not result.truncated

    def test_line_window(self, ws: Workspace) -> None:
        result = files.read_file(ws, "long.txt", start_line=10, max_lines=3, max_bytes=MAX)
        assert result.content == "line 10\nline 11\nline 12"
        assert (result.start_line, result.end_line, result.total_lines) == (10, 12, 1000)
        assert result.truncated

    def test_start_past_end(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="past the end"):
            files.read_file(ws, "src/util.py", start_line=50, max_bytes=MAX)

    def test_binary_rejected(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="binary"):
            files.read_file(ws, "blob.bin", max_bytes=MAX)

    def test_size_limit(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="byte limit"):
            files.read_file(ws, "long.txt", max_bytes=100)

    def test_directory_rejected(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="not a regular file"):
            files.read_file(ws, "src", max_bytes=MAX)


class TestSearchFiles:
    def test_plain_text_case_insensitive(self, ws: Workspace) -> None:
        result = files.search_files(ws, "todo", max_bytes=MAX)
        # The hidden directory and the binary file are skipped.
        assert [(m.path, m.line) for m in result.matches] == [("src/app.py", 5)]
        assert result.matches[0].text == "# TODO: handle errors"

    def test_case_sensitive(self, ws: Workspace) -> None:
        result = files.search_files(ws, "todo", case_sensitive=True, max_bytes=MAX)
        assert result.matches == []

    def test_regex_and_glob(self, ws: Workspace) -> None:
        result = files.search_files(ws, r"^def \w+\(", regex=True, glob="*.py", max_bytes=MAX)
        assert sorted(m.path for m in result.matches) == ["src/app.py", "src/util.py"]

    def test_single_file(self, ws: Workspace) -> None:
        result = files.search_files(ws, "line 99", path="long.txt", max_bytes=MAX)
        assert [m.line for m in result.matches] == [99, *range(990, 1000)]

    def test_max_results(self, ws: Workspace) -> None:
        result = files.search_files(ws, "line", path="long.txt", max_results=5, max_bytes=MAX)
        assert len(result.matches) == 5
        assert result.truncated

    def test_invalid_regex(self, ws: Workspace) -> None:
        with pytest.raises(ToolError, match="invalid regular expression"):
            files.search_files(ws, "(", regex=True, max_bytes=MAX)


def test_render_tree(ws: Workspace) -> None:
    tree = files.render_tree(ws)
    lines = tree.splitlines()
    assert lines[0] == "./"
    assert "  src/" in lines
    assert "    app.py" in lines
    assert not any(".hidden" in line for line in lines)
