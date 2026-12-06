"""Read-only SQL queries against SQLite databases in the workspace."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from mcp_tool_server.tools.sandbox import Workspace

# Authorizer action codes a read-only SELECT needs. Anything else (writes,
# ATTACH, DDL, transactions, most pragmas) is denied before it runs.
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}
_READ_ONLY_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "table_list",
    "index_list",
    "index_info",
    "foreign_key_list",
}
MAX_CELL_CHARS = 2_000


class SqlResult(BaseModel):
    database: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int = Field(description="Number of rows returned.")
    truncated: bool = Field(description="True if the query produced more than max_rows rows.")
    elapsed_ms: float


def _authorizer(action: int, arg1: str | None, arg2: str | None, *_: object) -> int:
    if action in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and (arg1 or "").lower() in _READ_ONLY_PRAGMAS:
        # For these introspection pragmas arg2 is the table/index name, never
        # a value being assigned, so they are safe with or without it.
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _cell(value: Any) -> Any:
    if isinstance(value, bytes):
        return f"<blob {len(value)} bytes>"
    if isinstance(value, str) and len(value) > MAX_CELL_CHARS:
        return value[:MAX_CELL_CHARS] + "..."
    return value


def sqlite_query(
    ws: Workspace,
    database: str,
    sql: str,
    params: list[Any] | None = None,
    max_rows: int = 200,
    *,
    timeout: float,
) -> SqlResult:
    target = ws.resolve_file(database)
    if not sql.strip():
        raise ToolError("sql must not be empty")

    uri = f"{target.as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        raise ToolError(f"could not open database: {exc}") from exc

    started = time.monotonic()
    deadline = started + timeout
    try:
        conn.set_authorizer(_authorizer)
        # Returning non-zero from the progress handler aborts the statement.
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        cursor = conn.execute(sql, params or [])
        columns = [d[0] for d in cursor.description or []]
        fetched = cursor.fetchmany(max_rows + 1)
    except sqlite3.Error as exc:
        message = str(exc)
        if "interrupted" in message:
            message = f"query exceeded the {timeout}s time limit"
        elif "not authorized" in message:
            message = "statement not allowed: only read-only SELECT queries are permitted"
        raise ToolError(f"SQLite error: {message}") from exc
    finally:
        conn.close()

    rows = [[_cell(v) for v in row] for row in fetched[:max_rows]]
    return SqlResult(
        database=ws.relative(target),
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=len(fetched) > max_rows,
        elapsed_ms=round((time.monotonic() - started) * 1000, 2),
    )
