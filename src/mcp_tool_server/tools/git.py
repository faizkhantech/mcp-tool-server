"""Read-only summary of a git repository inside the workspace."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from mcp_tool_server.tools.sandbox import Workspace

GIT_TIMEOUT = 10.0
FIELD_SEP = "\x1f"

# Repository-local config can make plain read commands run arbitrary programs
# (core.fsmonitor, core.pager, diff drivers). Override the relevant keys so
# inspecting an untrusted checkout cannot execute anything.
_SAFE_CONFIG = (
    "-c", "core.fsmonitor=false",
    "-c", "core.pager=cat",
    "-c", "core.hooksPath=/dev/null",
    "-c", "diff.external=",
    "-c", "color.ui=false",
)  # fmt: skip


class Commit(BaseModel):
    sha: str
    author: str
    date: str = Field(description="Author date, ISO 8601.")
    subject: str


class GitInfo(BaseModel):
    repo_root: str = Field(description="Repository root, relative to the workspace.")
    branch: str | None = Field(description="Current branch, or null on a detached HEAD.")
    head: str | None = Field(description="HEAD commit SHA, or null in an empty repository.")
    is_dirty: bool
    changed_files: list[str] = Field(description="Porcelain status lines, e.g. ' M src/app.py'.")
    remotes: dict[str, str]
    recent_commits: list[Commit]


def _git(args: list[str], cwd: Path, ceiling: Path) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git")
    if git is None:
        raise ToolError("git is not installed on the server")
    env = {
        **os.environ,
        # Stop repository discovery at the workspace boundary so a workspace
        # nested inside a larger repo does not leak the parent's history.
        "GIT_CEILING_DIRECTORIES": str(ceiling.parent),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    }
    try:
        return subprocess.run(
            [git, *_SAFE_CONFIG, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"git {args[0]} timed out after {GIT_TIMEOUT}s") from exc


def _redact(url: str) -> str:
    """Drop credentials from remote URLs like https://user:token@host/repo."""
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and "@" in parts.netloc:
        host = parts.netloc.rsplit("@", 1)[1]
        return urlunsplit(parts._replace(netloc=host))
    return url


def git_info(ws: Workspace, path: str = ".", max_commits: int = 10) -> GitInfo:
    target = ws.resolve(path)
    cwd = target if target.is_dir() else target.parent

    top = _git(["rev-parse", "--show-toplevel"], cwd, ws.root)
    if top.returncode != 0:
        raise ToolError(f"{path!r} is not inside a git repository")
    repo_root = Path(top.stdout.strip()).resolve()
    if not repo_root.is_relative_to(ws.root):
        raise ToolError(f"{path!r} belongs to a repository outside the workspace")

    branch_proc = _git(["symbolic-ref", "--quiet", "--short", "HEAD"], repo_root, ws.root)
    branch = branch_proc.stdout.strip() or None

    head_proc = _git(["rev-parse", "--verify", "--quiet", "HEAD"], repo_root, ws.root)
    head = head_proc.stdout.strip() or None

    status = _git(["status", "--porcelain=v1", "--untracked-files=normal"], repo_root, ws.root)
    if status.returncode != 0:
        raise ToolError(f"git status failed: {status.stderr.strip()}")
    changed = [line for line in status.stdout.splitlines() if line.strip()]

    remotes: dict[str, str] = {}
    for line in _git(["remote", "-v"], repo_root, ws.root).stdout.splitlines():
        name, _, rest = line.partition("\t")
        if rest.endswith("(fetch)"):
            remotes[name] = _redact(rest.removesuffix("(fetch)").strip())

    commits: list[Commit] = []
    if head and max_commits > 0:
        fmt = FIELD_SEP.join(["%H", "%an", "%aI", "%s"])
        log = _git(["log", f"-n{max_commits}", f"--format={fmt}"], repo_root, ws.root)
        for line in log.stdout.splitlines():
            sha, author, date, subject = line.split(FIELD_SEP, 3)
            commits.append(Commit(sha=sha, author=author, date=date, subject=subject))

    return GitInfo(
        repo_root=ws.relative(repo_root),
        branch=branch,
        head=head,
        is_dirty=bool(changed),
        changed_files=changed,
        remotes=remotes,
        recent_commits=commits,
    )
