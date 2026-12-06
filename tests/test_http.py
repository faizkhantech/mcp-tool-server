import dataclasses

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.config import ServerConfig
from mcp_tool_server.tools.http import fetch_url

pytestmark = pytest.mark.anyio


def mock(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


async def test_fetches_text(config: ServerConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"].startswith("mcp-tool-server/")
        return httpx.Response(200, text="hello", headers={"content-type": "text/plain"})

    result = await fetch_url("https://example.com/a", config, transport=mock(handler))
    assert result.status_code == 200
    assert result.text == "hello"
    assert result.headers["content-type"] == "text/plain"
    assert not result.truncated


async def test_wildcard_subdomain(config: ServerConfig) -> None:
    transport = mock(lambda r: httpx.Response(200, json={"ok": True}))
    result = await fetch_url("https://api.example.org/v1", config, transport=transport)
    assert result.text == '{"ok":true}'


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://evil.com/", "not in the allowlist"),
        ("https://example.org/", "not in the allowlist"),  # only subdomains are allowed
        ("https://notexample.com/", "not in the allowlist"),
        ("file:///etc/passwd", "only http and https"),
        ("ftp://example.com/x", "only http and https"),
        ("https://user:pw@example.com/", "credentials"),
        ("https:///nohost", "no host"),
    ],
)
async def test_rejects_disallowed_urls(config: ServerConfig, url: str, message: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be sent")

    with pytest.raises(ToolError, match=message):
        await fetch_url(url, config, transport=mock(handler))


async def test_disabled_without_allowlist(config: ServerConfig) -> None:
    closed = dataclasses.replace(config, allowed_hosts=())
    with pytest.raises(ToolError, match="outbound HTTP is disabled"):
        await fetch_url("https://example.com", closed)


async def test_redirect_to_disallowed_host_is_blocked(config: ServerConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    with pytest.raises(ToolError, match=r"169\.254\.169\.254"):
        await fetch_url("https://example.com/", config, transport=mock(handler))


async def test_follows_allowed_redirect(config: ServerConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, text=f"at {request.url.path}")

    result = await fetch_url("https://example.com/old", config, transport=mock(handler))
    assert result.url == "https://example.com/new"
    assert result.text == "at /new"


async def test_redirect_loop(config: ServerConfig) -> None:
    transport = mock(lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(ToolError, match="too many redirects"):
        await fetch_url("https://example.com/", config, transport=transport)


async def test_truncates_large_body(config: ServerConfig) -> None:
    transport = mock(lambda r: httpx.Response(200, text="x" * 5000))
    result = await fetch_url("https://example.com/", config, max_bytes=100, transport=transport)
    assert result.bytes_read == 100
    assert result.truncated
    assert result.text == "x" * 100


async def test_max_bytes_cannot_exceed_server_cap(config: ServerConfig) -> None:
    small = dataclasses.replace(config, max_fetch_bytes=10)
    transport = mock(lambda r: httpx.Response(200, text="y" * 50))
    result = await fetch_url("https://example.com/", small, max_bytes=10_000, transport=transport)
    assert result.bytes_read == 10


async def test_binary_body_not_returned(config: ServerConfig) -> None:
    transport = mock(
        lambda r: httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
    )
    result = await fetch_url("https://example.com/i.png", config, transport=transport)
    assert result.text is None
    assert result.bytes_read == 4


async def test_timeout_becomes_tool_error(config: ServerConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ToolError, match="timed out"):
        await fetch_url("https://example.com/", config, transport=mock(handler))


async def test_connection_error_becomes_tool_error(config: ServerConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ToolError, match="request failed"):
        await fetch_url("https://example.com/", config, transport=mock(handler))
