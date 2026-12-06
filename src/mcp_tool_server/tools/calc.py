"""A small arithmetic evaluator that never calls ``eval``.

The expression is parsed with :mod:`ast` and walked node by node. Only number
literals, arithmetic operators, comparisons, a fixed set of constants and a
whitelist of math/statistics functions are accepted, so there is no way to
reach attributes, builtins or imports.
"""

from __future__ import annotations

import ast
import math
import operator
import statistics
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

MAX_EXPRESSION_LENGTH = 1_000
MAX_EXPONENT = 10_000
MAX_FACTORIAL = 1_000
MAX_INT_BITS = 13_000  # ~3,900 decimal digits, below CPython's int->str limit

Number = int | float


class CalculationResult(BaseModel):
    expression: str
    result: Number | bool


def _factorial(n: Number) -> int:
    if not float(n).is_integer() or n < 0:
        raise ValueError("factorial is only defined for non-negative integers")
    if n > MAX_FACTORIAL:
        raise ValueError(f"factorial argument must be <= {MAX_FACTORIAL}")
    return math.factorial(int(n))


def _variadic(fn: Callable[[list[Number]], Number]) -> Callable[..., Number]:
    """Allow both ``mean(1, 2, 3)`` and ``mean([1, 2, 3])``."""

    def wrapper(*args: Any) -> Number:
        if len(args) == 1 and isinstance(args[0], list | tuple):
            values = list(args[0])
        else:
            values = list(args)
        if not values:
            raise ValueError(f"{fn.__name__} needs at least one value")
        return fn(values)

    wrapper.__name__ = fn.__name__
    return wrapper


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "floor": math.floor,
    "ceil": math.ceil,
    "factorial": _factorial,
    "gcd": math.gcd,
    "hypot": math.hypot,
    "degrees": math.degrees,
    "radians": math.radians,
    "min": _variadic(min),
    "max": _variadic(max),
    "sum": _variadic(sum),
    "mean": _variadic(statistics.fmean),
    "median": _variadic(statistics.median),
    "stdev": _variadic(statistics.stdev),
}

CONSTANTS: dict[str, Number] = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf}

BINARY_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

COMPARE_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _check_size(value: Any) -> Any:
    if isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
        raise ValueError("result is too large")
    return value


def _eval(node: ast.AST) -> Any:
    match node:
        case ast.Expression(body=body):
            return _eval(body)
        case ast.Constant(value=value) if isinstance(value, int | float) and not isinstance(
            value, bool
        ):
            return value
        case ast.Name(id=name):
            if name in CONSTANTS:
                return CONSTANTS[name]
            raise ValueError(f"unknown name {name!r}")
        case ast.BinOp(left=left, op=op, right=right) if type(op) in BINARY_OPS:
            lhs, rhs = _eval(left), _eval(right)
            if isinstance(op, ast.Pow) and abs(rhs) > MAX_EXPONENT:
                raise ValueError(f"exponent must be within +/-{MAX_EXPONENT}")
            return _check_size(BINARY_OPS[type(op)](lhs, rhs))
        case ast.UnaryOp(op=op, operand=operand) if type(op) in UNARY_OPS:
            return UNARY_OPS[type(op)](_eval(operand))
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            current = _eval(left)
            for op, comparator in zip(ops, comparators, strict=True):
                if type(op) not in COMPARE_OPS:
                    raise ValueError(f"unsupported comparison {type(op).__name__}")
                nxt = _eval(comparator)
                if not COMPARE_OPS[type(op)](current, nxt):
                    return False
                current = nxt
            return True
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return [_eval(e) for e in elts]
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in FUNCTIONS:
            return _check_size(FUNCTIONS[name](*[_eval(a) for a in args]))
        case ast.Call(func=ast.Name(id=name)):
            raise ValueError(f"unknown or unsupported function {name!r}")
    raise ValueError(f"unsupported syntax: {type(node).__name__}")


def calculate(expression: str) -> CalculationResult:
    expression = expression.strip()
    if not expression:
        raise ToolError("expression must not be empty")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise ToolError(f"expression is longer than {MAX_EXPRESSION_LENGTH} characters")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"could not parse expression: {exc.msg}") from exc
    try:
        result = _eval(tree)
    except ZeroDivisionError as exc:
        raise ToolError("division by zero") from exc
    except (ValueError, TypeError, OverflowError, statistics.StatisticsError) as exc:
        raise ToolError(f"could not evaluate expression: {exc}") from exc
    if isinstance(result, list):
        raise ToolError("expression must evaluate to a single number")
    if isinstance(result, complex):
        raise ToolError("complex results are not supported")
    if isinstance(result, float) and not math.isfinite(result):
        raise ToolError("result is not a finite number")
    return CalculationResult(expression=expression, result=result)
