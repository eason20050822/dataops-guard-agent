"""Result-set comparison against independently written SQLite references."""

import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from backend.guardrails import execute_readonly
from backend.models import Row, Run

Matrix = list[list[str | int | float | None]]


@dataclass(frozen=True)
class Expected:
    part: int
    columns: list[str]
    ordered: bool
    values: Matrix


def reference(path: Path, case: dict) -> list[Expected]:
    parts = []
    for item in case["gold"]:
        # Probe one extra row. A truncated gold must never certify a truncated answer.
        rows = execute_readonly(path, item["sql"], max_rows=201)
        if len(rows) > 200:
            raise ValueError(f"Gold exceeds row budget {case['id']} / {item['part']}")
        values = [list(row.values()) for row in rows]
        if not rows or any(len(row) != len(item["columns"]) for row in values):
            raise ValueError(f"Invalid gold shape {case['id']} / {item['part']}")
        parts.append(Expected(item["part"], item["columns"], item["ordered"], values))
    return parts


def _equal(a, b) -> bool:
    if type(a) in (int, float) and type(b) in (int, float):
        if type(a) is int and type(b) is int:
            return a == b
        return math.isclose(a, b, abs_tol=0.011, rel_tol=0)
    return type(a) is type(b) and a == b


def same_rows(actual: Matrix, expected: Matrix, ordered: bool) -> bool:
    """Preserve duplicates; do not turn groups into sets or ignore a missing row."""
    if len(actual) != len(expected):
        return False

    def matches(row, other) -> bool:
        return len(row) == len(other) and all(_equal(a, b) for a, b in zip(row, other, strict=True))

    if ordered:
        return all(matches(row, other) for row, other in zip(actual, expected, strict=True))

    # Approximate equality is not transitive. A greedy match can consume the only
    # candidate for a later row. Match every row once via augmenting paths, n<=200.
    candidates = [[j for j, other in enumerate(expected) if matches(row, other)] for row in actual]
    owner: dict[int, int] = {}

    def assign(i: int, seen: set[int]) -> bool:
        for j in candidates[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or assign(owner[j], seen):
                owner[j] = i
                return True
        return False

    return all(
        assign(i, set()) for i in sorted(range(len(actual)), key=lambda i: len(candidates[i]))
    )


def _reconciled(run: Run) -> bool:
    if len(run.rows) != 2 or len(run.drills) < 3:
        return False
    a, b = run.rows

    def total(rows: list[Row], key: str) -> Decimal:
        return sum((Decimal(str(r[key])) for r in rows), Decimal(0))

    try:
        delta = Decimal(str(b["净GMV"])) - Decimal(str(a["净GMV"]))
        refund = Decimal(str(b["退款金额"]))
        return (
            total(run.drills[0].rows, "净额变化") == delta
            and total(run.drills[1].rows, "退款金额") == refund
            and total(run.drills[2].rows, "退款金额") == refund
            and bool(run.analysis.summary)
        )
    except (KeyError, ArithmeticError):
        return False


def assess(run: Run, expected: list[Expected], *, attribution: bool = False) -> dict:
    """Return a compact, inspectable first mismatch instead of a boolean-only leaderboard."""

    def outcome(
        ok: bool, detail: str, part: Expected, rows: Matrix, columns: list[str] | None = None
    ) -> dict:
        # Preview unordered aggregates by dimension, even when SQLite chose
        # a different scan order. Preserve order-sensitive queries verbatim.
        def display(values: Matrix) -> Matrix:
            if part.ordered or columns is not None:
                return values[:8]
            return sorted(values, key=lambda row: tuple(str(x) for x in row))[:8]

        return {
            "passed": ok,
            "detail": detail,
            "part": part.part,
            "columns": part.columns,
            "actual_columns": columns if columns is not None else part.columns,
            "expected": display(part.values),
            "actual": display(rows),
            "expected_count": len(part.values),
            "actual_count": len(rows),
        }

    if run.status != "completed":
        return outcome(False, run.message or "没有可比较的结果", expected[0], [])
    sets = [run.rows, *(d.rows for d in run.drills)]
    main = []
    for gold in expected:
        if gold.part >= len(sets):
            return outcome(False, "缺少下钻证据", gold, [])
        rows = sets[gold.part]
        if any(set(gold.columns).difference(row) for row in rows):
            return outcome(
                False,
                "缺少目标指标或分组列",
                gold,
                [list(row.values()) for row in rows],
                list(rows[0]) if rows else [],
            )
        values = [[row[key] for key in gold.columns] for row in rows]
        if not same_rows(values, gold.values, gold.ordered):
            detail = (
                "结果行数不符"
                if len(values) != len(gold.values)
                else "数值、维度或排序与参考不一致"
            )
            result = outcome(False, detail, gold, values)
            if gold.ordered and len(values) == len(gold.values):
                index = next(
                    idx
                    for idx, row in enumerate(values)
                    if not same_rows([row], [gold.values[idx]], True)
                )
                result["detail"] += f"（第 {index + 1} 行）"
                result.update(
                    actual=[values[index]], expected=[gold.values[index]], mismatch_index=index
                )
            return result
        if gold.part == 0:
            main = values
    if attribution and not _reconciled(run):
        return outcome(False, "归因证据无法对账", expected[0], main)
    return outcome(True, "周期及下钻对账通过" if attribution else "结果集一致", expected[0], main)


def rate(passed: int, total: int) -> dict:
    return {
        "passed": passed,
        "total": total,
        "pct": round(passed * 100 / total, 2) if total else None,
    }
