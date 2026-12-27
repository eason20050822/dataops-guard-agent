"""Isolated, reproducible repairs of one known plan. Only these synthetic queries are exported."""

from dataclasses import dataclass
from pathlib import Path

from backend.agent.grounding import ground
from backend.agent.healing import (
    ExecutionFailed,
    Rewrite,
    run_with_repair,
    template_rewriter,
    validate_plan,
)
from backend.agent.planner import compile_sql
from backend.guardrails import execute_readonly, guard_sql
from backend.models import Repair, Row

QUESTION = "2025 Q4 华东按月份看有效 GMV"
# This independent reference uses order-level existence predicates and integer
# cents, whereas the generated plan left-joins refunds and rounds after SUM.
REFERENCE = """
SELECT STRFTIME('%Y-%m', o.order_date) AS "月份",
       SUM(CAST(ROUND(o.paid_amount * 100) AS INTEGER)) / 100.0 AS "有效GMV"
FROM orders o
WHERE o.status = 'paid'
  AND o.order_date >= '2025-10-01' AND o.order_date < '2026-01-01'
  AND EXISTS (
      SELECT 1 FROM users u
      WHERE u.user_id = o.user_id AND u.is_test = 0 AND u.region = '华东'
  )
  AND NOT EXISTS (
      SELECT 1 FROM refunds r
      WHERE r.order_id = o.order_id AND r.amount >= o.paid_amount
  )
GROUP BY STRFTIME('%Y-%m', o.order_date) ORDER BY 1
""".strip()


@dataclass(frozen=True)
class Fault:
    id: str
    title: str
    original: str
    corrupted: str

    def inject(self, sql: str) -> str:
        if self.original not in sql or self.corrupted in sql:
            raise ValueError(f"Fault point no longer matches the compiled plan: {self.id}")
        return sql.replace(self.original, self.corrupted)


FAULTS = (
    Fault("H01", "列名漂移", "o.paid_amount", "o.gross_paid"),
    Fault("H02", "语法缺失", "ORDER BY 1", "ORDER BY 1 WHERE ("),
    Fault("H03", "状态枚举写错", "'paid'", "'completed'"),
    Fault("H04", "别名错误", "o.order_date", "mistyped.order_date"),
    Fault("H05", "字段缺少限定", "u.user_id = o.user_id", "u.user_id = user_id"),
)


@dataclass(frozen=True)
class Trial:
    repairs: list[Repair]
    detail: str
    generated: str
    approved: str
    rows: list[Row]

    def passed(self, reference: list[Row]) -> bool:
        # The SQL text may legitimately differ. Compare all named columns in
        # month order, down to the cent, and never give credit for a first try.
        return bool(
            self.repairs and self.repairs[-1].succeeded and self.rows and self.rows == reference
        )


def _trial(path: Path, sql: str, rewrite: Rewrite | None) -> Trial:
    generated = ""
    history: list[Repair] = []

    def observe(previous: str, diagnostic: str, attempt: int) -> str | None:
        nonlocal generated
        candidate = rewrite(previous, diagnostic, attempt) if rewrite else None
        if candidate:
            generated = candidate
        return candidate

    callback = observe if rewrite else None
    try:
        # The same two gates and the same shared retry budget as Agent.stream.
        reviewed = validate_plan(sql, callback, history)
        out = run_with_repair(path, reviewed, callback, prior=history)
    except ExecutionFailed as exc:
        return Trial(exc.repairs, exc.reason, generated, "", [])
    if out.rows and not out.repairs:
        raise ValueError("Injected query returned rows without a repair")
    detail = out.repairs[0].reason if out.repairs else "结果为空"
    return Trial(out.repairs, detail, generated, out.sql, out.rows)


def measure_repairs(snapshots: dict[int, Path], architectures: tuple[str, ...]) -> list[dict]:
    data = ground(QUESTION, [])
    if data.intent is None:
        raise ValueError("The repair experiment needs a bound metric")

    def build() -> str:
        return compile_sql(data.intent, data.context)

    canonical = build()
    rewrite = template_rewriter(build)
    expected = {seed: execute_readonly(path, REFERENCE) for seed, path in snapshots.items()}
    for seed, path in snapshots.items():
        if len(expected[seed]) != 3 or execute_readonly(path, canonical) != expected[seed]:
            raise ValueError(f"Original plan and independent reference disagree on seed {seed}")
    results = []
    for fault in FAULTS:
        sql = fault.inject(canonical)
        item = {"id": fault.id, "title": fault.title}
        for variant in architectures:
            trials = {
                seed: _trial(path, sql, rewrite if variant == "full" else None)
                for seed, path in snapshots.items()
            }
            primary = next(iter(trials.values()))
            item[variant] = {
                "passed": all(t.passed(expected[s]) for s, t in trials.items()),
                "attempts": len(primary.repairs),
                "detail": primary.detail,
            }
            if variant == "full":
                item["trace"] = {
                    "question": QUESTION,
                    "fault_sql": sql,
                    "before": fault.corrupted,
                    "after": fault.original,
                    "generated_sql": primary.generated,
                    "approved_sql": primary.approved,
                    "reference_sql": guard_sql(REFERENCE),
                    "repairs": [step.model_dump() for step in primary.repairs],
                    "samples": [
                        {
                            "seed": seed,
                            "expected": expected[seed],
                            "actual": t.rows,
                            "attempts": len(t.repairs),
                            "passed": t.passed(expected[seed]),
                        }
                        for seed, t in trials.items()
                    ],
                }
        results.append(item)
    return results
