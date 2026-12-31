"""Small equivalence classes for SQLite expressions and exact calendar intervals.

This is not a theorem prover. In particular, arithmetic is not reassociated:
integer division, NULL propagation and LEFT JOINs make that unsound.
"""

import re
from calendar import monthrange
from datetime import date
from functools import lru_cache

from sqlglot import exp, parse_one


def sql(node: exp.Expression) -> str:
    return node.sql(dialect="sqlite")


def conjuncts(node: exp.Expression) -> list[exp.Expression]:
    node = node.unnest()
    if isinstance(node, exp.And):
        return [*conjuncts(node.this), *conjuncts(node.expression)]
    # Do not descend through OR, EXISTS, NOT, CASE, HAVING, etc.
    return [node]


def signature(node: exp.Expression) -> tuple:
    """Use physical column identity, exact literals and every operator argument."""
    node = node.unnest()
    if isinstance(node, exp.Column):
        return ("column", node.table.lower(), node.name.lower())
    if isinstance(node, exp.Identifier):
        return ("id", node.name.lower())
    if isinstance(node, exp.Literal):
        return ("text" if node.is_string else "number", node.name)
    if isinstance(node, exp.In) and len(node.expressions) == 1 and not node.args.get("query"):
        return signature(exp.EQ(this=node.this.copy(), expression=node.expressions[0].copy()))
    if isinstance(node, (exp.EQ, exp.NEQ, exp.Mul, exp.Or)):
        a, b = signature(node.this), signature(node.expression)
        return (node.key, *sorted((a, b), key=repr))
    if isinstance(node, (exp.GT, exp.GTE)):
        return (
            "lt" if isinstance(node, exp.GT) else "lte",
            signature(node.expression),
            signature(node.this),
        )
    if isinstance(node, (exp.LT, exp.LTE)):
        return node.key, signature(node.this), signature(node.expression)
    parts = []
    for name, arg in sorted(node.args.items()):
        if arg is None or arg == []:
            continue
        if isinstance(arg, list):
            value = tuple(signature(item) for item in arg)
        elif isinstance(arg, exp.Expression):
            value = signature(arg)
        elif isinstance(node, exp.Anonymous) and name == "this":
            value = str(arg).upper()
        else:
            value = arg
        parts.append((name, value))
    return node.key, tuple(parts)


@lru_cache(maxsize=1024)
def expected_key(text: str) -> tuple:
    return signature(parse_one(text, read="sqlite"))


def fits(node: exp.Expression, options: tuple[str, ...], *, rounded: bool = False) -> bool:
    node = node.unnest()
    if rounded and isinstance(node, exp.Round):
        digits = node.args.get("decimals")
        if not isinstance(digits, exp.Literal) or not digits.is_int or digits.name != "2":
            return False
        node = node.this
    key = signature(node)
    return any(key == expected_key(x) for x in options)


def _date(value: str) -> date | None:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _prefix(value: str) -> tuple[date, date] | None:
    if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2})?", value):
        return None
    first = _date(value + ("-01-01" if len(value) == 4 else "-01"))
    if first:
        month = 12 if len(value) == 4 else first.month
        return first, date(first.year, month, monthrange(first.year, month)[1])
    return None


def _text(value: exp.Expression | None) -> str:
    if isinstance(value, exp.Date) and not value.expression:
        value = value.this
    return value.name if isinstance(value, exp.Literal) and value.is_string else ""


def time_bounds(node: exp.Expression, field: str) -> tuple[int | None, int | None] | None:
    """Inclusive ordinals over a column constrained to ISO calendar dates."""
    node = node.unnest()
    if not isinstance(node, (exp.Between, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.Like)):
        return None
    source = node.this
    op = node.key
    if isinstance(node, exp.Between):
        lo, hi = _text(node.args["low"]), _text(node.args["high"])
    else:
        value = _text(node.expression)
        if not value and op != "like":
            value, source = _text(source), node.expression
            op = {"gt": "lt", "gte": "lte", "lt": "gt", "lte": "gte", "eq": "eq"}[op]
        lo = hi = value
    if not lo or not hi:
        return None
    if fits(source, (field, f"DATE({field})")):
        if op == "like":
            if not lo.endswith("-%"):
                return None
            prefix = _prefix(lo[:-2])
            return tuple(d.toordinal() for d in prefix) if prefix else None
        first, last = _date(lo), _date(hi)
    else:
        width = len(lo)
        if width not in (4, 7) or len(hi) != width or op == "like":
            return None
        fmt = "%Y" if width == 4 else "%Y-%m"
        if not fits(source, (f"SUBSTR({field},1,{width})", f"STRFTIME('{fmt}',{field})")):
            return None
        left, right = _prefix(lo), _prefix(hi)
        if not left or not right:
            return None
        first = left[1] if op == "gt" else left[0]
        last = right[0] if op == "lt" else right[1]
    if not first or not last:
        return None
    a, b = first.toordinal(), last.toordinal()
    if op in {"gt", "gte"}:
        return a + int(op == "gt"), None
    if op in {"lt", "lte"}:
        return None, b - int(op == "lt")
    return a, b


def exact_period(predicates: list[exp.Expression], field: str, start: str, end: str) -> set[int]:
    bounds = [time_bounds(p, field) for p in predicates]
    target = date.fromisoformat(start).toordinal(), date.fromisoformat(end).toordinal()
    hits = {idx for idx, pair in enumerate(bounds) if pair == target}
    low = {idx for idx, pair in enumerate(bounds) if pair == (target[0], None)}
    high = {idx for idx, pair in enumerate(bounds) if pair == (None, target[1])}
    if low and high:
        return hits | low | high
    # A year and a *complete* set of zero-padded month strings also
    # identify an exact window, but a month number alone never does.
    first, last = date.fromordinal(target[0]), date.fromordinal(target[1])
    if (
        first.year != last.year
        or first.day != 1
        or last.day != monthrange(last.year, last.month)[1]
    ):
        return hits
    year = date(first.year, 1, 1).toordinal(), date(first.year, 12, 31).toordinal()
    years = {idx for idx, pair in enumerate(bounds) if pair == year}
    if not years:
        return hits
    lo, hi = f"{first.month:02}", f"{last.month:02}"
    members = ", ".join(f"'{m:02}'" for m in range(first.month, last.month + 1))
    expressions = []
    for source in (f"SUBSTR({field},6,2)", f"STRFTIME('%m',{field})"):
        expressions.extend([f"{source} BETWEEN '{lo}' AND '{hi}'", f"{source} IN ({members})"])
    months = {idx for idx, atom in enumerate(predicates) if fits(atom, tuple(expressions))}
    return hits | years | months if months else hits


def invalid_calendar_literal(text: str) -> bool:
    # A valid YYYY-MM prefix used with STRFTIME/SUBSTR is not a malformed
    # date. Do not split a two-digit month into separate month/day digits.
    if re.fullmatch(r"[12][0-9]{3}-[0-9]{2}", text):
        return _prefix(text) is None
    shape = r"[12][0-9]{3}(?:[-/.][0-9]{1,2}[-/.][0-9]{1,2}|[0-9]{4})"
    return bool(re.fullmatch(shape, text) and not _date(text))
