import sqlite3

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.tools.sandbox import Workspace
from mcp_tool_server.tools.sqlite import sqlite_query

DB = "data/evals.db"


def run(ws: Workspace, sql: str, **kwargs):
    return sqlite_query(ws, DB, sql, timeout=5.0, **kwargs)


def test_select(ws: Workspace) -> None:
    result = run(ws, "SELECT model, accuracy FROM runs ORDER BY accuracy DESC")
    assert result.columns == ["model", "accuracy"]
    assert result.rows == [["large", 0.82], ["base", 0.74], ["small", 0.61]]
    assert result.row_count == 3
    assert not result.truncated


def test_parameters(ws: Workspace) -> None:
    result = run(ws, "SELECT model FROM runs WHERE accuracy > ?", params=[0.7])
    assert sorted(r[0] for r in result.rows) == ["base", "large"]


def test_max_rows(ws: Workspace) -> None:
    result = run(ws, "SELECT id FROM runs", max_rows=2)
    assert result.row_count == 2
    assert result.truncated


def test_blobs_are_summarised(ws: Workspace) -> None:
    result = run(ws, "SELECT notes FROM runs WHERE model = 'small'")
    assert result.rows == [["<blob 2 bytes>"]]


def test_schema_introspection(ws: Workspace) -> None:
    tables = run(ws, "SELECT name FROM sqlite_master WHERE type = 'table'")
    assert tables.rows == [["runs"]]
    info = run(ws, "PRAGMA table_info('runs')")
    assert [row[1] for row in info.rows] == ["id", "model", "accuracy", "notes"]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM runs",
        "INSERT INTO runs (model) VALUES ('x')",
        "UPDATE runs SET model = 'x'",
        "DROP TABLE runs",
        "CREATE TABLE t (x)",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA journal_mode = WAL",
    ],
)
def test_writes_are_blocked(ws: Workspace, sql: str) -> None:
    with pytest.raises(ToolError, match="SQLite error"):
        run(ws, sql)
    # The database is untouched.
    conn = sqlite3.connect(ws.root / DB)
    assert conn.execute("SELECT count(*) FROM runs").fetchone() == (3,)
    conn.close()


def test_multiple_statements_rejected(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="one statement"):
        run(ws, "SELECT 1; SELECT 2")


def test_syntax_error(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="syntax error"):
        run(ws, "SELEKT * FROM runs")


def test_timeout(ws: Workspace) -> None:
    slow = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c"
    with pytest.raises(ToolError, match="time limit"):
        sqlite_query(ws, DB, slow, timeout=0.2)


def test_not_a_database(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="SQLite error"):
        sqlite_query(ws, "README.md", "SELECT 1 FROM sqlite_master", timeout=1.0)


def test_database_outside_workspace(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="escapes the workspace"):
        sqlite_query(ws, "../outside.txt", "SELECT 1", timeout=1.0)
