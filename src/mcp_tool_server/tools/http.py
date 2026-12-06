"""Outbound HTTP GET restricted to an allowlist of hosts."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

import httpx
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from mcp_tool_server import __version__
from mcp_tool_server.config import ServerConfig

MAX_REDIRECTS = 5
TEXT_TYPES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/javascript",
        "application/x-ndjson",
        "application/yaml",
    }
)
FORWARDED_HEADERS = ("content-type", "content-length", "last-modified", "etag", "cache-control")


class FetchResult(BaseModel):
    url: str = Field(description="Final URL after redirects.")
    status_code: int
    content_type: str | None
    headers: dict[str, str]
    bytes_read: int
    truncated: bool = Field(description="True if the body was cut off at the size limit.")
    text: str | None = Field(description="Decoded body for textual content types, else null.")


def _check_url(url: str, config: ServerConfig) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ToolError(f"only http and https URLs are supported, got {parts.scheme or 'none'!r}")
    if not parts.hostname:
        raise ToolError(f"URL has no host: {url!r}")
    if parts.username or parts.password:
        raise ToolError("URLs with embedded credentials are not allowed")
    if not config.allowed_hosts:
        raise ToolError(
            "outbound HTTP is disabled; start the server with --allow-host or set "
            "MCP_TOOL_ALLOWED_HOSTS to enable it"
        )
    if not config.host_allowed(parts.hostname):
        raise ToolError(
            f"host {parts.hostname!r} is not in the allowlist ({', '.join(config.allowed_hosts)})"
        )


def _is_text(content_type: str | None) -> bool:
    if not content_type:
        return True
    media_type = content_type.split(";", 1)[0].strip().lower()
    return (
        media_type.startswith("text/")
        or media_type in TEXT_TYPES
        or media_type.endswith(("+json", "+xml"))
    )


async def fetch_url(
    url: str,
    config: ServerConfig,
    max_bytes: int | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FetchResult:
    """GET ``url``, following redirects only to hosts that are also allowed.

    ``transport`` exists so tests can plug in ``httpx.MockTransport``.
    """
    limit = min(max_bytes or config.max_fetch_bytes, config.max_fetch_bytes)
    headers = {"User-Agent": f"mcp-tool-server/{__version__}"}
    timeout = httpx.Timeout(config.http_timeout)

    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, transport=transport, headers=headers
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            _check_url(current, config)
            try:
                async with client.stream("GET", current) as response:
                    if response.is_redirect and "location" in response.headers:
                        current = urljoin(current, response.headers["location"])
                        continue
                    body = bytearray()
                    truncated = False
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > limit:
                            del body[limit:]
                            truncated = True
                            break
                    content_type = response.headers.get("content-type")
                    text = None
                    if _is_text(content_type):
                        text = bytes(body).decode(response.encoding or "utf-8", errors="replace")
                    return FetchResult(
                        url=str(response.url),
                        status_code=response.status_code,
                        content_type=content_type,
                        headers={
                            k: v for k, v in response.headers.items() if k in FORWARDED_HEADERS
                        },
                        bytes_read=len(body),
                        truncated=truncated,
                        text=text,
                    )
            except httpx.TimeoutException as exc:
                raise ToolError(f"request timed out after {config.http_timeout}s") from exc
            except httpx.HTTPError as exc:
                raise ToolError(f"request failed: {exc}") from exc
    raise ToolError(f"too many redirects (more than {MAX_REDIRECTS})")
