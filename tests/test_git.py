from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.tools.git import git_info
from mcp_tool_server.tools.sandbox import Workspace


def test_repo_summary(ws: Workspace, git_repo: Path) -> None:
    info = git_info(ws, "repo")
    assert info.repo_root == "repo"
    assert info.branch == "main"
    assert info.head is not None and len(info.head) == 40
    assert [c.subject for c in info.recent_commits] == ["second commit", "first commit"]
    assert info.recent_commits[0].author == "Test"
    assert info.is_dirty
    assert "?? new.txt" in info.changed_files


def test_remote_credentials_are_redacted(ws: Workspace, git_repo: Path) -> None:
    info = git_info(ws, "repo")
    assert info.remotes == {"origin": "https://github.com/acme/repo.git"}


def test_path_inside_repo_and_commit_limit(ws: Workspace, git_repo: Path) -> None:
    info = git_info(ws, "repo/a.txt", max_commits=1)
    assert info.repo_root == "repo"
    assert len(info.recent_commits) == 1


def test_not_a_repo(ws: Workspace, git_repo: Path) -> None:
    # The workspace root itself is not a repository, and discovery must not
    # climb above it even if the test runs inside one.
    with pytest.raises(ToolError, match="not inside a git repository"):
        git_info(ws, "src")


def test_outside_workspace(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="escapes the workspace"):
        git_info(ws, "..")
