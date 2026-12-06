"""Server configuration.

Every setting can come from an environment variable so the server works when
launched by an MCP client that only lets you set ``env``. CLI flags (see
``cli.py``) override the environment.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

ENV_ROOT = "MCP_TOOL_ROOT"
ENV_ALLOWED_HOSTS = "MCP_TOOL_ALLOWED_HOSTS"
ENV_HTTP_TIMEOUT = "MCP_TOOL_HTTP_TIMEOUT"
ENV_MAX_FETCH_BYTES = "MCP_TOOL_MAX_FETCH_BYTES"
ENV_MAX_READ_BYTES = "MCP_TOOL_MAX_READ_BYTES"
ENV_SQL_TIMEOUT = "MCP_TOOL_SQL_TIMEOUT"


def parse_hosts(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """Normalise a comma separated string (or iterable) of host patterns."""
    if value is None:
        return ()
    items = value.split(",") if isinstance(value, str) else value
    hosts = []
    for item in items:
        host = item.strip().lower().rstrip(".")
        if host and host not in hosts:
            hosts.append(host)
    return tuple(hosts)


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """Runtime settings shared by all tools.

    Attributes:
        root: Workspace directory. File, data, SQLite and git tools cannot see
            anything outside it.
        allowed_hosts: Host patterns ``fetch_url`` may contact. ``example.com``
            matches exactly, ``*.example.com`` matches any subdomain, and ``*``
            allows every host. Empty means outbound HTTP is disabled.
        http_timeout: Total timeout in seconds for a single HTTP request.
        max_fetch_bytes: Response bodies are truncated after this many bytes.
        max_read_bytes: Files larger than this are refused by read/query tools.
        sql_timeout: Wall clock budget in seconds for a single SQLite query.
    """

    root: Path = field(default_factory=Path.cwd)
    allowed_hosts: tuple[str, ...] = ()
    http_timeout: float = 10.0
    max_fetch_bytes: int = 1_000_000
    max_read_bytes: int = 2_000_000
    sql_timeout: float = 5.0

    def __post_init__(self) -> None:
        root = Path(self.root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"workspace root is not a directory: {root}")
        object.__setattr__(self, "root", root)
        object.__setattr__(self, "allowed_hosts", parse_hosts(self.allowed_hosts))
        if self.http_timeout <= 0 or self.sql_timeout <= 0:
            raise ValueError("timeouts must be positive")
        if self.max_fetch_bytes <= 0 or self.max_read_bytes <= 0:
            raise ValueError("size limits must be positive")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServerConfig:
        """Build a config from environment variables, falling back to defaults."""
        env = os.environ if env is None else env
        defaults = cls.__dataclass_fields__
        return cls(
            root=Path(env.get(ENV_ROOT) or Path.cwd()),
            allowed_hosts=parse_hosts(env.get(ENV_ALLOWED_HOSTS)),
            http_timeout=float(env.get(ENV_HTTP_TIMEOUT) or defaults["http_timeout"].default),
            max_fetch_bytes=int(
                env.get(ENV_MAX_FETCH_BYTES) or defaults["max_fetch_bytes"].default
            ),
            max_read_bytes=int(env.get(ENV_MAX_READ_BYTES) or defaults["max_read_bytes"].default),
            sql_timeout=float(env.get(ENV_SQL_TIMEOUT) or defaults["sql_timeout"].default),
        )

    def with_overrides(self, **changes: object) -> ServerConfig:
        """Return a copy with the non-``None`` values in ``changes`` applied."""
        return replace(self, **{k: v for k, v in changes.items() if v is not None})

    def host_allowed(self, host: str) -> bool:
        """Return True if ``host`` matches one of the configured patterns."""
        host = host.lower().rstrip(".")
        for pattern in self.allowed_hosts:
            if pattern == "*" or pattern == host:
                return True
            if pattern.startswith("*.") and host.endswith(pattern[1:]):
                return True
        return False
