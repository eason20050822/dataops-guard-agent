"""A tiny, bounded arithmetic language. Python parses syntax, never executes it.

Only numeric constants, scalar variables and + - * / are admissible. Decimal
arithmetic keeps the cents in the accounting bridge. A missing denominator
yields None so the UI cannot label an undefined rate as zero.
"""

import ast
import math
import operator
import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, localcontext

Number = int | float
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,23}")
_CENTS = Decimal("0.01")
_ROW_LIMIT = 200


class SandboxError(ValueError):
    """No input text is copied into error messages."""


def is_number(value: object) -> bool:
    # Exact types exclude bool and any object with overloaded arithmetic.
    return type(value) in (int, float) and abs(value) <= 10**15 and math.isfinite(value)


def _number(x: Number) -> Decimal:
    if not is_number(x):
        raise SandboxError("仅接受有限且在范围内的数值。")
    return Decimal(str(x))


def _visit(node: ast.AST, names: dict[str, Decimal], depth: int = 0) -> Decimal | None:
    if depth > 10:
        raise SandboxError("计算表达式嵌套过深。")
    if isinstance(node, ast.Constant):
        return _number(node.value)
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        x = _visit(node.operand, names, depth + 1)
        return -x if x is not None and isinstance(node.op, ast.USub) else x
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left = _visit(node.left, names, depth + 1)
        right = _visit(node.right, names, depth + 1)
        if left is None or right is None or (isinstance(node.op, ast.Div) and not right):
            return None
        value = _OPERATORS[type(node.op)](left, right)
        if abs(value) > 10**24:
            raise SandboxError("中间结果超出统计计算范围。")
        return value
    raise SandboxError("只允许已声明的数值和加减乘除。")


def _round(value: Decimal) -> float:
    return float(value.quantize(_CENTS, rounding=ROUND_HALF_UP)) or 0.0


def calculate(expression: str, **values: Number) -> float | None:
    """Evaluate a closed scalar expression to two decimals, never arbitrary Python."""
    if type(expression) is not str or not 1 <= len(expression) <= 192:
        raise SandboxError("计算表达式长度必须在 1 至 192 个字符之间。")
    if len(values) > 12 or not all(_NAME.fullmatch(k) for k in values):
        raise SandboxError("统计变量不符合约定。")
    names = {k: _number(x) for k, x in values.items()}
    if not re.fullmatch(r"[a-z0-9_+*/(). \t-]+", expression):
        raise SandboxError("计算表达式含有未授权字符。")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise SandboxError("无法解析统计表达式。") from None
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise SandboxError("计算表达式过于复杂。")
    with localcontext() as ctx:
        ctx.prec = 34
        result = _visit(tree.body, names)
        return None if result is None else _round(result)


def total(values: Iterable[Number]) -> float:
    """Sum at most one result page. Round once after accumulation."""
    with localcontext() as ctx:
        ctx.prec = 34
        amount = Decimal(0)
        for index, value in enumerate(values):
            if index >= _ROW_LIMIT:
                raise SandboxError("统计输入超过单次查询上限。")
            amount += _number(value)
        return _round(amount)
