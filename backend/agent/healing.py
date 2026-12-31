"""Bounded read-only repair. Safety decisions are final, never fed into a retry."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from backend.guardrails import GuardViolation, execute_readonly, guard_sql
from backend.models import Repair, Row

if TYPE_CHECKING:
    from backend.contracts.runtime import ContractRunner

Rewrite = Callable[[str, str, int], str | None]


def template_rewriter(build: Callable[[], str]) -> Rewrite:
    """Regenerate from the bound intent only. Never relax filters on an empty result."""

    def recompile(previous: str, diagnostic: str, attempt: int) -> str | None:
        candidate = build()
        return candidate if guard_sql(candidate) != previous else None

    return recompile


class ExecutionFailed(RuntimeError):
    def __init__(self, reason: str, repairs: list[Repair]):
        self.repairs = repairs
        self.reason = reason
        super().__init__(f"{reason}，请核对时间范围、指标或表关联。")


@dataclass(frozen=True)
class Outcome:
    sql: str
    rows: list[Row]
    repairs: list[Repair]


def _problem(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, TimeoutError):
        return "查询超时", "timeout"
    if isinstance(exc, GuardViolation):
        if exc.code != "sql_syntax":
            raise exc
        return "SQL 语法错误", "syntax error"
    if isinstance(exc, sqlite3.OperationalError):
        if str(exc).startswith(("no such column:", "no such table:")):
            return "表或列不存在", str(exc)
        if str(exc).startswith("ambiguous column name:"):
            return "字段归属不明确", "ambiguous column"
        return "SQL 执行异常", "invalid SQL"
    raise exc


def validate_plan(sql: str, rewrite: Rewrite | None, repairs: list[Repair]) -> str:
    """Preparation must finish before confirmation. Invalid SQL is never presented as approved."""
    seen: set[str] = set()
    while True:
        try:
            safe = guard_sql(sql)
            if repairs:
                repairs[-1].succeeded = True
            return safe
        except GuardViolation as exc:
            reason, diagnostic = _problem(exc)
        seen.add(sql)
        if not rewrite or len(repairs) >= 3:
            raise ExecutionFailed(reason, repairs)
        replacement = rewrite(sql, diagnostic, len(repairs) + 1)
        if not replacement or replacement in seen:
            raise ExecutionFailed(reason, repairs)
        repairs.append(
            Repair(
                attempt=len(repairs) + 1,
                reason=reason,
                change="按 SQLite 语法改写并重新审查",
                succeeded=False,
            )
        )
        sql = replacement


def run_with_repair(
    path: Path,
    sql: str,
    rewrite: Rewrite | None,
    *,
    max_retries: int = 3,
    timeout_ms: int = 1500,
    prior: list[Repair] | None = None,
    on_error: Callable[[Exception], None] | None = None,
    semantic: "ContractRunner | None" = None,
) -> Outcome:
    """Initial attempt plus at most three rewrites, counting prior syntax repairs."""
    if semantic is not None:
        # The contract runner owns the shared attempt budget, observer and history.
        if (
            semantic.path != path
            or on_error is not None
            or prior is not None
            or max_retries != 3
            or timeout_ms != 1500
        ):
            raise ValueError("Conflicting semantic execution settings")
        return semantic.execute(sql, rewrite)
    history = list(prior or [])
    attempted: set[str] = set()
    max_retries = min(3, max(0, max_retries))
    last_empty: str | None = None
    while True:
        try:
            safe = guard_sql(sql)
            attempted.add(safe)
            rows = execute_readonly(path, safe, timeout_ms=timeout_ms)
            if rows and any(value is not None for row in rows for value in row.values()):
                if history:
                    history[-1].succeeded = True
                return Outcome(safe, rows, history)
            last_empty = safe
            reason, diagnostic = "结果为空", "empty result"
        except (GuardViolation, sqlite3.OperationalError, TimeoutError) as exc:
            if on_error is not None:
                on_error(exc)
            reason, diagnostic = _problem(exc)
        attempted.add(sql)
        candidate = None
        if rewrite and len(history) < max_retries:
            candidate = rewrite(sql, diagnostic, len(history) + 1)
        if not candidate or candidate in attempted:
            if last_empty is not None:
                return Outcome(last_empty, [], history)
            raise ExecutionFailed(reason, history)
        change = {
            "timeout": "改写聚合或联表方式，保持原范围",
            "empty result": "复核枚举值和时间边界",
            "ambiguous column": "补充表别名以消除歧义",
        }.get(diagnostic, "结合公开表结构重新生成 SQL")
        history.append(
            Repair(
                attempt=len(history) + 1,
                reason=reason,
                change=change,
                succeeded=False,
            )
        )
        sql = candidate
