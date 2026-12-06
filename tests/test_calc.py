import math

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_tool_server.tools.calc import calculate


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("2 ** 10", 1024),
        ("7 // 2", 3),
        ("7 % 4", 3),
        ("-3 + +5", 2),
        ("sqrt(16)", 4.0),
        ("round(pi, 3)", 3.142),
        ("max(3, 9, 4)", 9),
        ("mean([0.5, 0.7, 0.9])", 0.7),
        ("median(5, 1, 3)", 3),
        ("factorial(5)", 120),
        ("log(e)", 1.0),
        ("1 < 2 <= 2", True),
        ("3 == 4", False),
    ],
)
def test_valid_expressions(expression: str, expected: float) -> None:
    result = calculate(expression).result
    assert result == pytest.approx(expected)


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("__import__('os').system('ls')", "unsupported syntax"),
        ("open('/etc/passwd')", "unknown or unsupported function"),
        ("(1).__class__", "unsupported syntax"),
        ("x + 1", "unknown name"),
        ("'a' * 3", "unsupported syntax"),
        ("[1, 2]", "single number"),
        ("lambda: 1", "unsupported syntax"),
        ("1 / 0", "division by zero"),
        ("2 ** 100000", "exponent"),
        ("10 ** 5000", "too large"),
        ("factorial(5000)", "factorial argument"),
        ("sqrt(-1)", "could not evaluate"),
        ("(-8) ** 0.5", "complex"),
        ("1 +", "could not parse"),
        ("", "must not be empty"),
        ("1" * 2000, "longer than"),
        ("inf - inf", "finite"),
    ],
)
def test_rejected_expressions(expression: str, message: str) -> None:
    with pytest.raises(ToolError, match=message):
        calculate(expression)


def test_result_echoes_expression() -> None:
    result = calculate("  tau / 2 ")
    assert result.expression == "tau / 2"
    assert result.result == pytest.approx(math.pi)
