"""MCP server exposing sandboxed workspace, data, HTTP, SQLite and git tools to LLM agents."""

from mcp_tool_server.config import ServerConfig

__version__ = "0.1.0"

__all__ = ["ServerConfig", "__version__"]
