"""MCP server definition: tool, resource and prompt registration."""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_tool_server import __version__
from mcp_tool_server.config import ServerConfig
from mcp_tool_server.tools import calc, data, files, git, http, sqlite
from mcp_tool_server.tools.sandbox import Workspace

SERVER_NAME = "mcp-tool-server"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

INSTRUCTIONS = """\
Tools for working inside a sandboxed workspace directory. All paths are \
relative to the workspace root. Start with list_files or search_files to \
orient yourself, use read_file with start_line/max_lines for large files, \
and prefer query_records over read_file for CSV/JSON/JSONL data. \
Read the config://server resource to see limits and which hosts fetch_url \
may contact."""

READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
READ_ONLY_NETWORK = ToolAnnotations(read_only_hint=True, open_world_hint=True)


def build_server(config: ServerConfig, *, log_level: LogLevel = "WARNING") -> MCPServer:
    """Create a server whose tools operate on ``config.root``."""
    ws = Workspace(config.root)
    app = MCPServer(
        SERVER_NAME,
        title="MCP Tool Server",
        description="Sandboxed workspace, data, HTTP, SQLite and git tools for LLM agents.",
        instructions=INSTRUCTIONS,
        version=__version__,
        log_level=log_level,
    )

    # -- workspace files ---------------------------------------------------

    @app.tool(title="List files", annotations=READ_ONLY)
    def list_files(
        path: Annotated[str, Field(description="Directory to list, relative to the root.")] = ".",
        pattern: Annotated[
            str, Field(description="Glob matched against entry names, e.g. '*.py'.")
        ] = "*",
        recursive: Annotated[bool, Field(description="Descend into subdirectories.")] = False,
        include_hidden: Annotated[
            bool, Field(description="Include dotfiles and dot-directories such as .git.")
        ] = False,
        max_entries: Annotated[int, Field(ge=1, le=2000)] = 200,
    ) -> files.FileListing:
        """List files and directories in the workspace with their type and size."""
        return files.list_files(ws, path, pattern, recursive, include_hidden, max_entries)

    @app.tool(title="Read file", annotations=READ_ONLY)
    def read_file(
        path: Annotated[str, Field(description="File to read, relative to the root.")],
        start_line: Annotated[int, Field(ge=1, description="First line to return (1-based).")] = 1,
        max_lines: Annotated[int, Field(ge=1, le=5000, description="Maximum lines.")] = 400,
    ) -> files.FileContent:
        """Read a UTF-8 text file, optionally a window of lines.

        The result reports total_lines and whether the file was truncated, so
        large files can be paged through by advancing start_line.
        """
        return files.read_file(ws, path, start_line, max_lines, max_bytes=config.max_read_bytes)

    @app.tool(title="Search files", annotations=READ_ONLY)
    def search_files(
        query: Annotated[str, Field(description="Text (or regex, see `regex`) to look for.")],
        path: Annotated[str, Field(description="File or directory to search in.")] = ".",
        glob: Annotated[str, Field(description="Only search files whose name matches.")] = "*",
        regex: Annotated[bool, Field(description="Treat query as a Python regex.")] = False,
        case_sensitive: bool = False,
        max_results: Annotated[int, Field(ge=1, le=1000)] = 100,
    ) -> files.SearchResult:
        """Search text files in the workspace line by line, like grep.

        Hidden directories and binary files are skipped.
        """
        return files.search_files(
            ws,
            query,
            path,
            glob,
            regex,
            case_sensitive,
            max_results,
            max_bytes=config.max_read_bytes,
        )

    # -- data ----------------------------------------------------------------

    @app.tool(title="Query records", annotations=READ_ONLY)
    def query_records(
        path: Annotated[str, Field(description="A .csv, .tsv, .json, .jsonl or .ndjson file.")],
        filters: Annotated[
            list[data.Filter] | None,
            Field(description="All filters must match (logical AND)."),
        ] = None,
        fields: Annotated[
            list[str] | None, Field(description="Fields to return; dotted paths allowed.")
        ] = None,
        sort_by: Annotated[str | None, Field(description="Field to sort matches by.")] = None,
        descending: bool = False,
        group_by: Annotated[
            str | None, Field(description="Count matches per distinct value of this field.")
        ] = None,
        stats_field: Annotated[
            str | None,
            Field(description="Numeric field to summarise (count/mean/min/max) over matches."),
        ] = None,
        limit: Annotated[int, Field(ge=0, le=1000, description="Max records returned.")] = 50,
    ) -> data.QueryResult:
        """Filter, sort, group and summarise records in a tabular data file.

        Useful for evaluation outputs such as results.jsonl: e.g. filter
        passed == false, group_by task category, or get the mean of a score.
        Booleans average as 0/1, so stats_field on a pass/fail flag gives the
        pass rate.
        """
        return data.query_records(
            ws,
            path,
            filters,
            fields,
            sort_by,
            descending,
            group_by,
            stats_field,
            limit,
            max_bytes=config.max_read_bytes,
        )

    @app.tool(title="Calculate", annotations=READ_ONLY)
    def calculate(
        expression: Annotated[
            str,
            Field(
                description=(
                    "Arithmetic expression, e.g. '(3.5 + 2) * 4', 'sqrt(2) / 2', "
                    "'mean([0.71, 0.64, 0.8])'. Supports + - * / // % **, comparisons, "
                    "pi/e/tau and common math and statistics functions."
                )
            ),
        ],
    ) -> calc.CalculationResult:
        """Evaluate an arithmetic expression safely (no code execution)."""
        return calc.calculate(expression)

    # -- network ---------------------------------------------------------------

    @app.tool(title="Fetch URL", annotations=READ_ONLY_NETWORK)
    async def fetch_url(
        url: Annotated[str, Field(description="Absolute http(s) URL on an allowed host.")],
        max_bytes: Annotated[
            int | None,
            Field(ge=1, description="Truncate the body after this many bytes (capped by server)."),
        ] = None,
    ) -> http.FetchResult:
        """Fetch a URL with HTTP GET and return the status, headers and text body.

        Only hosts on the server's allowlist can be reached, including for
        redirects. Binary bodies are not returned, only their size.
        """
        return await http.fetch_url(url, config, max_bytes)

    # -- databases and repositories --------------------------------------------

    @app.tool(title="SQLite query", annotations=READ_ONLY)
    def sqlite_query(
        database: Annotated[str, Field(description="SQLite database file in the workspace.")],
        sql: Annotated[
            str,
            Field(
                description=(
                    "A single read-only SELECT statement. Inspect the schema with "
                    '"SELECT name, sql FROM sqlite_master" or "PRAGMA table_info(\'t\')".'
                )
            ),
        ],
        params: Annotated[
            list[Any] | None, Field(description="Values for ? placeholders in the query.")
        ] = None,
        max_rows: Annotated[int, Field(ge=1, le=5000)] = 200,
    ) -> sqlite.SqlResult:
        """Run a read-only SQL query against a SQLite database in the workspace."""
        return sqlite.sqlite_query(ws, database, sql, params, max_rows, timeout=config.sql_timeout)

    @app.tool(title="Git info", annotations=READ_ONLY)
    def git_info(
        path: Annotated[str, Field(description="Any path inside the repository.")] = ".",
        max_commits: Annotated[int, Field(ge=0, le=100)] = 10,
    ) -> git.GitInfo:
        """Summarise a git repo: branch, HEAD, uncommitted changes, remotes, recent commits."""
        return git.git_info(ws, path, max_commits)

    # -- resources -------------------------------------------------------------

    @app.resource(
        "config://server",
        name="server-config",
        title="Server configuration",
        mime_type="application/json",
    )
    def server_config() -> dict[str, Any]:
        """Workspace root, limits and HTTP allowlist the tools are running with."""
        return {
            "name": SERVER_NAME,
            "version": __version__,
            "workspace_root": str(config.root),
            "allowed_hosts": list(config.allowed_hosts),
            "http_timeout_seconds": config.http_timeout,
            "max_fetch_bytes": config.max_fetch_bytes,
            "max_read_bytes": config.max_read_bytes,
            "sql_timeout_seconds": config.sql_timeout,
        }

    @app.resource(
        "workspace://tree",
        name="workspace-tree",
        title="Workspace tree",
        mime_type="text/plain",
    )
    def workspace_tree() -> str:
        """Indented listing of the workspace, two levels deep, hidden entries excluded."""
        return files.render_tree(ws, max_depth=2)

    # -- prompts -----------------------------------------------------------------

    @app.prompt(title="Review a file")
    def review_file(
        path: Annotated[str, Field(description="File to review, relative to the root.")],
    ) -> str:
        """Ask the model to review a workspace file for bugs and clarity."""
        return (
            f"Review the file `{path}` in the workspace.\n\n"
            "1. Read it with the read_file tool (page through it if truncated).\n"
            "2. If it references other modules, use search_files to find them.\n"
            "3. Report concrete bugs first, then risky patterns, then readability issues. "
            "Quote line numbers for each finding and keep suggestions specific."
        )

    @app.prompt(title="Analyse evaluation results")
    def analyze_eval_results(
        path: Annotated[str, Field(description="Results file (.jsonl, .json or .csv).")],
        outcome_field: Annotated[
            str, Field(description="Boolean or numeric field holding the per-task outcome.")
        ] = "passed",
    ) -> str:
        """Ask the model to summarise an agent evaluation run stored as a data file."""
        return (
            f"Analyse the evaluation results in `{path}`.\n\n"
            f"- Call query_records with stats_field='{outcome_field}' and limit=0 to get the "
            "overall score and record count.\n"
            "- Look at the returned field list and pick a sensible grouping field (task type, "
            "category, difficulty); use group_by with a filter on the failing outcome to see "
            "where failures concentrate.\n"
            "- Pull a handful of failing records and look for shared causes.\n\n"
            "Finish with a short summary: overall result, weakest slices, and the most likely "
            "failure modes, citing the numbers you used."
        )

    return app
