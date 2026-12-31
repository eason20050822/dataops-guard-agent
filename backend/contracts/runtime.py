"""One attempt budget for syntax, contract, execution and cardinality failures."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from time import perf_counter

from backend.agent import healing
from backend.agent.healing import ExecutionFailed, Outcome, Rewrite
from backend.contracts.advice import advise
from backend.contracts.models import Attempt, ContractAudit, Probe
from backend.contracts.probes import hints, parallel_read
from backend.contracts.verifier import Verdict, verify_sql
from backend.guardrails import GuardViolation, guard_sql
from backend.llm.client import ContractFeedback
from backend.models import Repair


class ContractRunner:
    """Per-query state. A contract never changes when SQL is rewritten."""

    def __init__(
        self,
        path: Path,
        audit: ContractAudit,
        repairs: list[Repair] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ):
        self.path = path
        self.contract = audit.contract
        self.strategy = audit.strategy
        self.repairs = repairs if repairs is not None else []
        self.on_error = on_error
        self.attempts = [step for step in audit.attempts if step.status != "preview"]
        self.seen: set[str] = set()
        self.previous: Verdict | None = None

    @property
    def audit(self) -> ContractAudit:
        return ContractAudit(
            contract=self.contract, strategy=self.strategy, attempts=tuple(self.attempts)
        )

    def _retry(self, sql: str, rewrite: Rewrite | None, reason: str, diagnostic: str) -> str:
        if not rewrite or len(self.repairs) >= 3:
            raise ExecutionFailed(reason, self.repairs)
        n = len(self.repairs) + 1
        candidate = rewrite(sql, diagnostic, n)
        if not candidate:
            raise ExecutionFailed(reason, self.repairs)
        self.repairs.append(
            Repair(
                attempt=n,
                reason=reason,
                change="按违约子句定向改写并复核全部条件"
                if isinstance(diagnostic, ContractFeedback)
                else "复核 SQLite 语法与字段，并重新审查",
                succeeded=False,
            )
        )
        return candidate

    def prepare(self, sql: str, rewrite: Rewrite | None) -> str:
        """No reads. May be run before a one-use approval is issued."""
        while True:
            try:
                safe = guard_sql(sql)
            except GuardViolation as exc:
                if exc.code != "sql_syntax":
                    raise
                if self.on_error:
                    self.on_error(exc)
                self.attempts.append(
                    Attempt(
                        index=len(self.attempts) + 1, status="syntax", diagnostic="SQLite 语法错误"
                    )
                )
                if sql in self.seen:
                    raise ExecutionFailed("重复的语法错误", self.repairs) from exc
                self.seen.add(sql)
                sql = self._retry(sql, rewrite, "SQL 语法错误", "syntax error")
                continue
            if safe in self.seen:
                self.attempts.append(
                    Attempt(
                        index=len(self.attempts) + 1,
                        status="duplicate",
                        sql=safe,
                        diagnostic="重复候选，停止改写",
                    )
                )
                raise ExecutionFailed("模型重复生成相同查询", self.repairs)
            return safe

    def preview(self, safe: str) -> bool:
        verdict = verify_sql(safe, self.contract)
        self.attempts.append(
            Attempt(
                index=len(self.attempts) + 1,
                status="preview",
                sql=verdict.safe,
                checks=verdict.checks,
                changes=verdict.changes,
                diagnostic="" if verdict.passed else str(advise(self.contract, verdict, ())),
            )
        )
        return verdict.passed

    def _attempt(self, verdict: Verdict) -> tuple[Attempt, list[dict], str, str]:
        probes: tuple[Probe, ...] = ()
        index = len(self.attempts) + 1
        fields = dict(index=index, sql=verdict.safe, checks=verdict.checks, changes=verdict.changes)
        rows = []
        reason, diagnostic = "", ""
        wait = 0.0
        try:
            if not verdict.passed:
                if self.strategy == "full":
                    start = perf_counter()
                    probes = hints(self.path, verdict, self.contract)
                    wait = round((perf_counter() - start) * 1000, 3) if probes else 0.0
                status, reason = "semantic", "语义契约未通过"
            else:
                if self.strategy == "full":
                    rows, probes, wait = parallel_read(self.path, verdict, self.contract)
                else:
                    rows = healing.execute_readonly(self.path, verdict.safe)
                if any(p.state in {"multiplied", "inconclusive", "invalid"} for p in probes):
                    status, reason = "probe", "事实粒度未通过探针核验"
                elif (
                    any(p.kind == "baseline" and p.state == "empty" for p in probes)
                    or not rows
                    or not any(v is not None for row in rows for v in row.values())
                ):
                    status = "empty"
                    rows = []
                else:
                    status = "accepted"
            if reason:
                diagnostic = advise(self.contract, verdict, probes)
                rows = []
        except (sqlite3.OperationalError, TimeoutError) as exc:
            if self.on_error:
                self.on_error(exc)
            reason, diagnostic = healing._problem(exc)
            status = "execution"
        step = Attempt(
            **fields,
            status=status,
            probes=probes,
            probe_ms=round(sum(p.elapsed_ms for p in probes), 3),
            wait_ms=wait,
            diagnostic=str(diagnostic),
        )
        return step, rows, reason, diagnostic

    def execute(self, sql: str, rewrite: Rewrite | None) -> Outcome:
        while True:
            safe = self.prepare(sql, rewrite)
            self.seen.add(safe)
            verdict = verify_sql(safe, self.contract, self.previous)
            step, rows, reason, diagnostic = self._attempt(verdict)
            self.attempts.append(step)
            if not reason:
                if self.repairs and rows:
                    self.repairs[-1].succeeded = True
                return Outcome(safe, rows, self.repairs)
            self.previous = verdict
            sql = self._retry(safe, rewrite, reason, diagnostic)
