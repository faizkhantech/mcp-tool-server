"""End-to-end tests through a real MCP client connected in-process."""

import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from mcp_tool_server.config import ServerConfig
from mcp_tool_server.server import build_server

pytestmark = pytest.mark.anyio

EXPECTED_TOOLS = {
    "list_files",
    "read_file",
    "search_files",
    "query_records",
    "calculate",
    "fetch_url",
    "sqlite_query",
    "git_info",
}


@pytest.fixture
async def client(config: ServerConfig) -> AsyncIterator[Client]:
    async with Client(build_server(config)) as c:
        yield c


async def test_lists_all_tools_with_schemas(client: Client) -> None:
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED_TOOLS
    for tool in tools.values():
        assert tool.description, f"{tool.name} has no description"
        assert tool.input_schema["type"] == "object"
        assert tool.output_schema is not None
        assert tool.annotations is not None and tool.annotations.read_only_hint

    read_file = tools["read_file"].input_schema
    assert read_file["required"] == ["path"]
    assert read_file["properties"]["start_line"]["minimum"] == 1
    assert "description" in read_file["properties"]["path"]

    query = tools["query_records"].input_schema
    assert "filters" in query["properties"]
    assert tools["fetch_url"].annotations.open_world_hint


async def test_structured_tool_result(client: Client) -> None:
    result = await client.call_tool("read_file", {"path": "src/util.py"})
    assert not result.is_error
    assert result.structured_content["total_lines"] == 2
    # The same payload is also sent as JSON text for clients that ignore structured content.
    assert json.loads(result.content[0].text)["path"] == "src/util.py"


async def test_query_records_accepts_json_filters(client: Client) -> None:
    result = await client.call_tool(
        "query_records",
        {
            "path": "data/results.jsonl",
            "filters": [{"field": "passed", "op": "eq", "value": False}],
            "group_by": "category",
            "limit": 0,
        },
    )
    assert not result.is_error
    assert result.structured_content["group_counts"] == {"bash": 1, "python": 1}


async def test_sqlite_round_trip(client: Client) -> None:
    result = await client.call_tool(
        "sqlite_query", {"database": "data/evals.db", "sql": "SELECT count(*) AS n FROM runs"}
    )
    assert result.structured_content["rows"] == [[3]]


async def test_git_round_trip(client: Client, git_repo: Path) -> None:
    result = await client.call_tool("git_info", {"path": "repo", "max_commits": 1})
    assert not result.is_error
    assert result.structured_content["branch"] == "main"


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("read_file", {"path": "../outside.txt"}, "escapes the workspace"),
        ("calculate", {"expression": "__import__('os')"}, "unsupported function"),
        ("sqlite_query", {"database": "data/evals.db", "sql": "DELETE FROM runs"}, "read-only"),
        ("fetch_url", {"url": "https://evil.com"}, "not in the allowlist"),
        ("read_file", {"path": "x", "start_line": 0}, "start_line"),
        ("read_file", {}, "path"),
    ],
)
async def test_errors_are_returned_as_tool_errors(
    client: Client, tool: str, arguments: dict, message: str
) -> None:
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    assert message in result.content[0].text


async def test_unknown_tool(client: Client) -> None:
    result = await client.call_tool("rm_rf", {})
    assert result.is_error


async def test_config_resource(client: Client, config: ServerConfig) -> None:
    resources = {str(r.uri) for r in (await client.list_resources()).resources}
    assert {"config://server", "workspace://tree"} <= resources

    content = (await client.read_resource("config://server")).contents[0]
    payload = json.loads(content.text)
    assert payload["workspace_root"] == str(config.root)
    assert payload["allowed_hosts"] == ["example.com", "*.example.org"]


async def test_tree_resource(client: Client) -> None:
    text = (await client.read_resource("workspace://tree")).contents[0].text
    assert "  src/" in text.splitlines()


async def test_prompts(client: Client) -> None:
    prompts = {p.name: p for p in (await client.list_prompts()).prompts}
    assert set(prompts) == {"review_file", "analyze_eval_results"}
    args = {a.name: a.required for a in prompts["analyze_eval_results"].arguments}
    assert args == {"path": True, "outcome_field": False}

    result = await client.get_prompt("analyze_eval_results", {"path": "data/results.jsonl"})
    text = result.messages[0].content.text
    assert "data/results.jsonl" in text
    assert "stats_field='passed'" in text


async def test_stdio_subprocess(workspace: Path) -> None:
    """Launch the real CLI over stdio, the way Claude Desktop or Claude Code would."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_tool_server", "--root", str(workspace)],
    )
    async with Client(params) as c:
        assert c.server_info is not None and c.server_info.name == "mcp-tool-server"
        result = await c.call_tool("calculate", {"expression": "2 ** 8"})
        assert result.structured_content["result"] == 256
