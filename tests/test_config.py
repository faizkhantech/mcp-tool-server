from pathlib import Path

import pytest

from mcp_tool_server.cli import build_parser, load_config
from mcp_tool_server.config import ServerConfig, parse_hosts


def test_parse_hosts() -> None:
    assert parse_hosts(" Example.com, *.github.com,,example.com. ") == (
        "example.com",
        "*.github.com",
    )
    assert parse_hosts(None) == ()


def test_from_env(workspace: Path) -> None:
    config = ServerConfig.from_env(
        {
            "MCP_TOOL_ROOT": str(workspace),
            "MCP_TOOL_ALLOWED_HOSTS": "api.github.com,*.example.com",
            "MCP_TOOL_HTTP_TIMEOUT": "2.5",
            "MCP_TOOL_MAX_FETCH_BYTES": "1024",
        }
    )
    assert config.root == workspace.resolve()
    assert config.allowed_hosts == ("api.github.com", "*.example.com")
    assert config.http_timeout == 2.5
    assert config.max_fetch_bytes == 1024
    assert config.max_read_bytes == 2_000_000


def test_host_matching(workspace: Path) -> None:
    config = ServerConfig(root=workspace, allowed_hosts=("example.com", "*.github.com"))
    assert config.host_allowed("example.com")
    assert config.host_allowed("EXAMPLE.com.")
    assert config.host_allowed("api.github.com")
    assert not config.host_allowed("github.com")
    assert not config.host_allowed("sub.example.com")
    assert not config.host_allowed("evilgithub.com")
    assert ServerConfig(root=workspace, allowed_hosts=("*",)).host_allowed("anything.io")


def test_invalid_values(workspace: Path) -> None:
    with pytest.raises(ValueError, match="not a directory"):
        ServerConfig(root=workspace / "README.md")
    with pytest.raises(ValueError, match="timeouts"):
        ServerConfig(root=workspace, http_timeout=0)


def test_cli_flags_override_env(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_TOOL_ALLOWED_HOSTS", "from-env.com")
    monkeypatch.setenv("MCP_TOOL_SQL_TIMEOUT", "9")
    args = build_parser().parse_args(
        ["--root", str(workspace), "--allow-host", "a.com", "--allow-host", "b.com"]
    )
    config = load_config(args)
    assert config.root == workspace.resolve()
    assert config.allowed_hosts == ("a.com", "b.com")
    assert config.sql_timeout == 9.0


def test_cli_defaults() -> None:
    args = build_parser().parse_args([])
    assert args.transport == "stdio"
    assert (args.host, args.port) == ("127.0.0.1", 8000)
