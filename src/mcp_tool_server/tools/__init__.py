"""Tool implementations.

Each module holds plain functions that take explicit dependencies (the
workspace, the config) and raise ``ToolError`` for anticipated failures. They
know nothing about MCP registration, which keeps them easy to unit test;
``mcp_tool_server.server`` wires them onto the MCP server.
"""
