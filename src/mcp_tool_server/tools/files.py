"""Read-only workspace file tools: list, read and search."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from mcp_tool_server.tools.sandbox import Workspace, is_hidden, looks_binary

MAX_LINE_CHARS = 500


class FileEntry(BaseModel):
    path: str = Field(description="Path relative to the workspace root.")
    type: Literal["file", "dir", "symlink", "other"]
    size: int | None = Field(None, description="Size in bytes (files only).")


class FileListing(BaseModel):
    directory: str
    entries: list[FileEntry]
    truncated: bool = Field(description="True if more entries matched than were returned.")


class FileContent(BaseModel):
    path: str
    start_line: int
    end_line: int
    total_lines: int
    truncated: bool = Field(description="True if the file continues past end_line.")
    content: str


class SearchMatch(BaseModel):
    path: str
    line: int
    text: str


class SearchResult(BaseModel):
    query: str
    files_scanned: int
    matches: list[SearchMatch]
    truncated: bool


def _entry(ws: Workspace, path: Path) -> FileEntry:
    if path.is_symlink():
        kind: Literal["file", "dir", "symlink", "other"] = "symlink"
    elif path.is_dir():
        kind = "dir"
    elif path.is_file():
        kind = "file"
    else:
        kind = "other"
    size = path.stat().st_size if kind == "file" else None
    return FileEntry(path=ws.relative(path), type=kind, size=size)


def _walk(base: Path, root: Path, recursive: bool, include_hidden: bool) -> Iterator[Path]:
    """Yield paths under ``base`` depth first, in sorted order.

    Hidden directories are pruned rather than filtered, so a large ``.git`` or
    ``.venv`` is never traversed. Symlinked directories are not followed, and a
    symlink that resolves outside the workspace is skipped entirely.
    """
    if not include_hidden and base != root and is_hidden(base, root):
        include_hidden = True  # the caller explicitly asked for a hidden dir
    try:
        children = sorted(base.iterdir())
    except OSError:
        return
    for path in children:
        if not include_hidden and path.name.startswith("."):
            continue
        if not path.resolve().is_relative_to(root):
            continue
        yield path
        if recursive and path.is_dir() and not path.is_symlink():
            yield from _walk(path, root, recursive, include_hidden)


def list_files(
    ws: Workspace,
    path: str = ".",
    pattern: str = "*",
    recursive: bool = False,
    include_hidden: bool = False,
    max_entries: int = 200,
) -> FileListing:
    base = ws.resolve_dir(path)
    entries: list[FileEntry] = []
    truncated = False
    for item in _walk(base, ws.root, recursive, include_hidden):
        if not fnmatch.fnmatch(item.name, pattern):
            continue
        if len(entries) >= max_entries:
            truncated = True
            break
        entries.append(_entry(ws, item))
    return FileListing(directory=ws.relative(base), entries=entries, truncated=truncated)


def read_file(
    ws: Workspace,
    path: str,
    start_line: int = 1,
    max_lines: int = 400,
    *,
    max_bytes: int,
) -> FileContent:
    target = ws.resolve_file(path)
    size = target.stat().st_size
    if size > max_bytes:
        raise ToolError(
            f"{path!r} is {size} bytes, over the {max_bytes} byte limit; "
            "use search_files to locate the part you need"
        )
    raw = target.read_bytes()
    if looks_binary(raw[:8192]):
        raise ToolError(f"{path!r} looks like a binary file")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    total = len(lines)
    if start_line > max(total, 1):
        raise ToolError(f"start_line {start_line} is past the end of the file ({total} lines)")
    begin = start_line - 1
    selected = lines[begin : begin + max_lines]
    end_line = begin + len(selected)
    return FileContent(
        path=ws.relative(target),
        start_line=start_line,
        end_line=end_line,
        total_lines=total,
        truncated=end_line < total,
        content="\n".join(selected),
    )


def search_files(
    ws: Workspace,
    query: str,
    path: str = ".",
    glob: str = "*",
    regex: bool = False,
    case_sensitive: bool = False,
    max_results: int = 100,
    *,
    max_bytes: int,
) -> SearchResult:
    if not query:
        raise ToolError("query must not be empty")
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        pattern = re.compile(query if regex else re.escape(query), flags)
    except re.error as exc:
        raise ToolError(f"invalid regular expression: {exc}") from exc

    base = ws.resolve(path)
    candidates = [base] if base.is_file() else _walk(base, ws.root, True, False)

    matches: list[SearchMatch] = []
    scanned = 0
    truncated = False
    for file in candidates:
        if not file.is_file() or not fnmatch.fnmatch(file.name, glob):
            continue
        if file.stat().st_size > max_bytes:
            continue
        raw = file.read_bytes()
        if looks_binary(raw[:8192]):
            continue
        scanned += 1
        text = raw.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                if len(matches) >= max_results:
                    truncated = True
                    break
                matches.append(
                    SearchMatch(
                        path=ws.relative(file), line=lineno, text=line.strip()[:MAX_LINE_CHARS]
                    )
                )
        if truncated:
            break
    return SearchResult(query=query, files_scanned=scanned, matches=matches, truncated=truncated)


def render_tree(ws: Workspace, max_depth: int = 2, max_entries: int = 500) -> str:
    """Indented text tree of the workspace, hidden entries excluded."""
    lines = ["./"]

    def visit(directory: Path, depth: int) -> None:
        for path in _walk(directory, ws.root, recursive=False, include_hidden=False):
            if len(lines) > max_entries:
                return
            is_dir = path.is_dir() and not path.is_symlink()
            lines.append("  " * depth + path.name + ("/" if is_dir else ""))
            if is_dir and depth < max_depth:
                visit(path, depth + 1)

    visit(ws.root, 1)
    if len(lines) > max_entries:
        lines = [*lines[:max_entries], "  ... (truncated)"]
    return "\n".join(lines)
