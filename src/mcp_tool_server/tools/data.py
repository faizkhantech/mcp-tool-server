"""Filter, sort and summarise tabular files (CSV, TSV, JSON, JSON Lines).

This is aimed at the kind of files agent evaluation runs produce, such as a
``results.jsonl`` with one record per task, where an agent wants to ask
questions like "which tasks failed" or "pass rate per category" without
reading the whole file into its context.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from mcp_tool_server.tools.sandbox import Workspace

Operator = Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "exists"]
SUPPORTED_SUFFIXES = (".csv", ".tsv", ".json", ".jsonl", ".ndjson")


class Filter(BaseModel):
    field: str = Field(description="Field name; use dots for nested keys, e.g. 'metrics.score'.")
    op: Operator = Field("eq", description="Comparison operator.")
    value: Any = Field(
        None,
        description="Value to compare against. For 'in' pass a list; ignored for 'exists'.",
    )


class FieldStats(BaseModel):
    field: str
    count: int = Field(description="Number of numeric values found.")
    mean: float | None = None
    min: float | None = None
    max: float | None = None


class QueryResult(BaseModel):
    path: str
    total_records: int
    matched: int
    fields: list[str] = Field(description="Top-level fields seen in the file.")
    records: list[dict[str, Any]]
    truncated: bool
    group_counts: dict[str, int] | None = None
    stats: FieldStats | None = None


def load_records(path: Path) -> list[dict[str, Any]]:
    """Parse a supported file into a list of dict records."""
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        return [dict(row) for row in csv.DictReader(io.StringIO(text), delimiter=delimiter)]
    if suffix in (".jsonl", ".ndjson"):
        records = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ToolError(f"invalid JSON on line {lineno}: {exc.msg}") from exc
            records.append(item if isinstance(item, dict) else {"value": item})
        return records
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ToolError(f"invalid JSON at line {exc.lineno}: {exc.msg}") from exc
        if isinstance(data, dict):
            # Accept the common {"results": [...]} wrapper shape.
            lists = [v for v in data.values() if isinstance(v, list)]
            if len(lists) != 1:
                return [data]
            data = lists[0]
        if not isinstance(data, list):
            raise ToolError("JSON file must contain an array of objects")
        return [item if isinstance(item, dict) else {"value": item} for item in data]
    raise ToolError(f"unsupported file type {suffix!r}; expected one of {SUPPORTED_SUFFIXES}")


_MISSING = object()


def get_field(record: dict[str, Any], dotted: str) -> Any:
    current: Any = record
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return _MISSING
    return current


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _equal(a: Any, b: Any) -> bool:
    """Loose equality that copes with CSV values arriving as strings."""
    if isinstance(a, bool) or isinstance(b, bool):
        ba, bb = _as_bool(a), _as_bool(b)
        return ba is not None and ba == bb
    na, nb = _as_number(a), _as_number(b)
    if na is not None and nb is not None:
        return na == nb
    if a == b:
        return True
    return isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip()


def _matches(record: dict[str, Any], flt: Filter) -> bool:
    actual = get_field(record, flt.field)
    if flt.op == "exists":
        return actual is not _MISSING and actual is not None
    if actual is _MISSING:
        return False
    match flt.op:
        case "eq":
            return _equal(actual, flt.value)
        case "ne":
            return not _equal(actual, flt.value)
        case "contains":
            if isinstance(actual, list):
                return any(_equal(item, flt.value) for item in actual)
            return str(flt.value).lower() in str(actual).lower()
        case "in":
            if not isinstance(flt.value, list):
                raise ToolError("the 'in' operator needs a list value")
            return any(_equal(actual, candidate) for candidate in flt.value)
    a, b = _as_number(actual), _as_number(flt.value)
    if a is None or b is None:
        a, b = str(actual), str(flt.value)  # type: ignore[assignment]
    match flt.op:
        case "gt":
            return a > b  # type: ignore[operator]
        case "gte":
            return a >= b  # type: ignore[operator]
        case "lt":
            return a < b  # type: ignore[operator]
        case _:
            return a <= b  # type: ignore[operator]


def _sort_key(field: str) -> Any:
    def key(record: dict[str, Any]) -> tuple[int, float, str]:
        value = get_field(record, field)
        if value is _MISSING or value is None:
            return (2, 0.0, "")
        number = _as_number(value)
        if number is not None:
            return (0, number, "")
        return (1, 0.0, str(value))

    return key


def _group_key(value: Any) -> str:
    if value is _MISSING:
        return "<missing>"
    return value if isinstance(value, str) else json.dumps(value)


def _project(record: dict[str, Any], fields: list[str] | None) -> dict[str, Any]:
    if not fields:
        return record
    out = {}
    for name in fields:
        value = get_field(record, name)
        out[name] = None if value is _MISSING else value
    return out


def query_records(
    ws: Workspace,
    path: str,
    filters: list[Filter] | None = None,
    fields: list[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    group_by: str | None = None,
    stats_field: str | None = None,
    limit: int = 50,
    *,
    max_bytes: int,
) -> QueryResult:
    target = ws.resolve_file(path)
    if target.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ToolError(
            f"unsupported file type {target.suffix!r}; expected one of {SUPPORTED_SUFFIXES}"
        )
    size = target.stat().st_size
    if size > max_bytes:
        raise ToolError(f"{path!r} is {size} bytes, over the {max_bytes} byte limit")

    records = load_records(target)
    seen_fields: dict[str, None] = {}
    for record in records:
        seen_fields.update(dict.fromkeys(record))

    matched = [r for r in records if all(_matches(r, f) for f in filters or [])]
    if sort_by:
        matched.sort(key=_sort_key(sort_by), reverse=descending)

    group_counts = None
    if group_by:
        counter: Counter[str] = Counter()
        for record in matched:
            counter[_group_key(get_field(record, group_by))] += 1
        group_counts = dict(counter.most_common())

    stats = None
    if stats_field:
        numbers = [
            n
            for r in matched
            if (v := get_field(r, stats_field)) is not _MISSING and (n := _as_number(v)) is not None
        ]
        stats = FieldStats(
            field=stats_field,
            count=len(numbers),
            mean=sum(numbers) / len(numbers) if numbers else None,
            min=min(numbers) if numbers else None,
            max=max(numbers) if numbers else None,
        )

    return QueryResult(
        path=ws.relative(target),
        total_records=len(records),
        matched=len(matched),
        fields=list(seen_fields),
        records=[_project(r, fields) for r in matched[:limit]],
        truncated=len(matched) > limit,
        group_counts=group_counts,
        stats=stats,
    )
