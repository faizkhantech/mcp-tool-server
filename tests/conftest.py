import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from mcp_tool_server.config import ServerConfig
from mcp_tool_server.tools.sandbox import Workspace

RESULTS = [
    {"task_id": "t1", "category": "bash", "passed": True, "score": 1.0, "meta": {"steps": 4}},
    {"task_id": "t2", "category": "bash", "passed": False, "score": 0.2, "meta": {"steps": 19}},
    {"task_id": "t3", "category": "python", "passed": True, "score": 0.9, "meta": {"steps": 7}},
    {"task_id": "t4", "category": "python", "passed": False, "score": 0.0, "meta": {"steps": 30}},
    {"task_id": "t5", "category": "docker", "passed": True, "score": 0.8, "meta": {"steps": 11}},
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "README.md").write_text("# Demo\n\nA demo workspace.\n")
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text(
        "import os\n\n\ndef main():\n    # TODO: handle errors\n    print('hello')\n"
    )
    (src / "util.py").write_text("def add(a, b):\n    return a + b\n")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "secret.txt").write_text("TODO hidden\n")
    (root / "blob.bin").write_bytes(b"\x00\x01\x02TODO")
    (root / "long.txt").write_text("".join(f"line {i}\n" for i in range(1, 1001)))

    data = root / "data"
    data.mkdir()
    (data / "results.jsonl").write_text("\n".join(json.dumps(r) for r in RESULTS) + "\n")
    (data / "results.json").write_text(json.dumps({"results": RESULTS}))
    (data / "runs.csv").write_text(
        "run,model,accuracy,passed\n1,small,0.61,false\n2,base,0.74,true\n3,large,0.82,true\n"
    )

    db = sqlite3.connect(data / "evals.db")
    db.executescript(
        """
        CREATE TABLE runs (id INTEGER PRIMARY KEY, model TEXT, accuracy REAL, notes BLOB);
        INSERT INTO runs (model, accuracy, notes) VALUES
            ('small', 0.61, x'00ff'), ('base', 0.74, NULL), ('large', 0.82, NULL);
        """
    )
    db.commit()
    db.close()

    # A sibling file outside the workspace, used by escape tests.
    (tmp_path / "outside.txt").write_text("you should not see this\n")
    return root


@pytest.fixture
def ws(workspace: Path) -> Workspace:
    return Workspace(workspace)


@pytest.fixture
def config(workspace: Path) -> ServerConfig:
    return ServerConfig(root=workspace, allowed_hosts=("example.com", "*.example.org"))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def git_repo(workspace: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = workspace / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "first commit")
    (repo / "a.txt").write_text("two\n")
    _git(repo, "commit", "-q", "-am", "second commit")
    _git(repo, "remote", "add", "origin", "https://user:token@github.com/acme/repo.git")
    (repo / "new.txt").write_text("untracked\n")
    return repo
