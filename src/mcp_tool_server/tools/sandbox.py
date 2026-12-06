"""Path resolution confined to the workspace root."""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError


class Workspace:
    """Resolves user supplied paths against a fixed root directory.

    Every path an agent passes in goes through :meth:`resolve`. Paths are
    interpreted relative to the root (a leading ``/`` is treated as the
    workspace root, not the filesystem root), symlinks are resolved, and the
    final location must still be inside the root. That blocks ``../`` tricks
    as well as symlinks that point out of the workspace.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def resolve(self, path: str = ".", *, must_exist: bool = True) -> Path:
        if "\x00" in path:
            raise ToolError("path contains a NUL byte")
        relative = path.strip().lstrip("/\\") or "."
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root):
            raise ToolError(f"path escapes the workspace root: {path!r}")
        if must_exist and not candidate.exists():
            raise ToolError(f"no such file or directory: {path!r}")
        return candidate

    def resolve_file(self, path: str) -> Path:
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"not a regular file: {path!r}")
        return target

    def resolve_dir(self, path: str = ".") -> Path:
        target = self.resolve(path)
        if not target.is_dir():
            raise ToolError(f"not a directory: {path!r}")
        return target

    def relative(self, path: Path) -> str:
        """Render an absolute path inside the workspace as a POSIX relative path."""
        rel = path.relative_to(self.root).as_posix()
        return rel or "."


def is_hidden(path: Path, root: Path) -> bool:
    """True if any component of ``path`` below ``root`` starts with a dot."""
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def looks_binary(chunk: bytes) -> bool:
    return b"\x00" in chunk
