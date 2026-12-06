import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.tools.data import Filter, query_records
from mcp_tool_server.tools.sandbox import Workspace

MAX = 1_000_000


def query(ws: Workspace, path: str, **kwargs):
    return query_records(ws, path, max_bytes=MAX, **kwargs)


def test_reads_jsonl(ws: Workspace) -> None:
    result = query(ws, "data/results.jsonl")
    assert result.total_records == result.matched == 5
    assert result.fields == ["task_id", "category", "passed", "score", "meta"]
    assert not result.truncated


def test_unwraps_single_list_in_json_object(ws: Workspace) -> None:
    result = query(ws, "data/results.json")
    assert result.total_records == 5


def test_filters_and_projection(ws: Workspace) -> None:
    result = query(
        ws,
        "data/results.jsonl",
        filters=[Filter(field="passed", op="eq", value=False)],
        fields=["task_id", "meta.steps"],
    )
    assert result.records == [
        {"task_id": "t2", "meta.steps": 19},
        {"task_id": "t4", "meta.steps": 30},
    ]


def test_numeric_filters_on_nested_field(ws: Workspace) -> None:
    result = query(
        ws,
        "data/results.jsonl",
        filters=[
            Filter(field="meta.steps", op="gte", value=10),
            Filter(field="category", op="in", value=["bash", "docker"]),
        ],
        fields=["task_id"],
    )
    assert [r["task_id"] for r in result.records] == ["t2", "t5"]


def test_sort_and_limit(ws: Workspace) -> None:
    result = query(ws, "data/results.jsonl", sort_by="score", descending=True, limit=2)
    assert [r["task_id"] for r in result.records] == ["t1", "t3"]
    assert result.truncated
    assert result.matched == 5


def test_group_by_and_stats(ws: Workspace) -> None:
    result = query(
        ws,
        "data/results.jsonl",
        filters=[Filter(field="passed", op="eq", value=False)],
        group_by="category",
        limit=0,
    )
    assert result.group_counts == {"bash": 1, "python": 1}
    assert result.records == []

    pass_rate = query(ws, "data/results.jsonl", stats_field="passed", limit=0).stats
    assert pass_rate is not None
    assert pass_rate.count == 5
    assert pass_rate.mean == pytest.approx(0.6)


def test_csv_values_are_coerced(ws: Workspace) -> None:
    result = query(
        ws,
        "data/runs.csv",
        filters=[
            Filter(field="accuracy", op="gt", value=0.7),
            Filter(field="passed", op="eq", value=True),
        ],
        stats_field="accuracy",
    )
    assert [r["model"] for r in result.records] == ["base", "large"]
    assert result.stats is not None
    assert result.stats.max == pytest.approx(0.82)


def test_contains_and_exists(ws: Workspace) -> None:
    flt = Filter(field="model", op="contains", value="AR")
    contains = query(ws, "data/runs.csv", filters=[flt])
    assert [r["model"] for r in contains.records] == ["large"]
    missing = query(ws, "data/results.jsonl", filters=[Filter(field="nope", op="exists")])
    assert missing.matched == 0


def test_unsupported_suffix(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="unsupported file type"):
        query(ws, "README.md")


def test_invalid_jsonl(ws: Workspace) -> None:
    (ws.root / "bad.jsonl").write_text('{"a": 1}\n{oops}\n')
    with pytest.raises(ToolError, match="line 2"):
        query(ws, "bad.jsonl")


def test_in_requires_list(ws: Workspace) -> None:
    with pytest.raises(ToolError, match="needs a list"):
        query(ws, "data/runs.csv", filters=[Filter(field="model", op="in", value="base")])
