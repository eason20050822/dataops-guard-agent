"""Five observable stages. The SSE stream exposes evidence and decisions, never hidden reasoning."""

import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from time import perf_counter
from uuid import uuid4

from backend.agent.attribution import attribution_queries, population_query, trend_query
from backend.agent.audit import AuditLog
from backend.agent.clarification import alternatives
from backend.agent.conversation import (
    REDACTED,
    Conversations,
    Snapshot,
    bind,
    requests_population_comparison,
    resolve,
    trace_for,
)
from backend.agent.grounding import Grounding, ground
from backend.agent.healing import (
    ExecutionFailed,
    Rewrite,
    run_with_repair,
    template_rewriter,
    validate_plan,
)
from backend.agent.intent import SUPPORTED_METRICS, Clarify, Intent
from backend.agent.planner import compile_sql
from backend.agent.qualifiers import ChoiceRequired
from backend.agent.session import Receipt, Receipts
from backend.config import Settings
from backend.contracts.compiler import compile_contract, eligible
from backend.contracts.models import ContractAudit
from backend.contracts.review import review_rows
from backend.contracts.runtime import ContractRunner
from backend.guardrails import GuardViolation, check_prompt, execute_readonly, guard_sql
from backend.guardrails.policy import has_private_value
from backend.llm import LLMClient, LLMError
from backend.memory import MemoryStore, conservative_match
from backend.memory.terms import expand
from backend.models import STAGE_TITLES, STAGES, Ask, Chart, Drill, Experience, Feedback, Run, Stage
from backend.semantic_layer.catalog import literal_metrics
from backend.warehouse import ensure_warehouse

_RAW_SQL = re.compile(
    r"^\s*(?:select|with|drop|delete|update|insert|alter|attach|pragma|create|replace|vacuum|detach|truncate)\b",
    re.I,
)
_PRIVATE_VALUE = re.compile(
    r"[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:1[3-9]\d|000)(?:[ .-]?\d){8}(?!\d)|\bsk-[a-z0-9_-]{10,}", re.I
)


@dataclass
class _Flow:
    result: Run
    since: float
    previous: Snapshot | None = None

    def mark(self, detail: str, status: str = "ok") -> Stage:
        index = len(self.result.stages)
        duration = max(0, round((perf_counter() - self.since) * 1000, 2))
        event = Stage(
            key=STAGES[index],
            label=STAGE_TITLES[index],
            status=status,
            detail=detail,
            elapsed_ms=duration,
        )
        self.result.stages.append(event)
        self.result.elapsed_ms = round(sum(stage.elapsed_ms for stage in self.result.stages), 2)
        self.since = perf_counter()
        return event


class Agent:
    def __init__(self, settings: Settings, llm: LLMClient | None = None):
        self.settings = settings
        self.warehouse = ensure_warehouse(settings.warehouse)
        self.memory = MemoryStore(settings.state)
        self.audit = AuditLog(settings.state)
        self.llm = llm or LLMClient()
        self.receipts = Receipts()
        self.conversations = Conversations()

    def ask(
        self,
        question: str,
        *,
        memory: bool = True,
        confirm: bool = False,
        session_id: str | None = None,
    ) -> Run:
        events = self.stream(
            Ask(question=question, memory=memory, confirm=confirm, session_id=session_id)
        )
        return next(event for event in events if isinstance(event, Run))

    def confirm(self, run_id: str) -> Run:
        return next(event for event in self.resume(run_id) if isinstance(event, Run))

    def resume(self, run_id: str) -> Iterator[Stage | Run]:
        """One-use confirmation. Execute exactly the statements the user reviewed."""
        receipt = self.receipts.get(run_id, approve=True)
        run = receipt.run.model_copy(deep=True)
        if (
            run.conversation
            and run.conversation.session_id
            and run.conversation.slots
            and self.conversations.read(run.conversation.session_id) is not receipt.previous
        ):
            raise LookupError("会话已更新或过期，请重新提交并确认当前问题。")
        run.stages[-1].status = "ok"
        run.stages[-1].detail = f"已确认 {len(receipt.statements)} 条只读查询，执行前重复校验。"
        run.status, run.message, run.audit, run.drills = "completed", "", None, []
        flow = _Flow(run, perf_counter(), receipt.previous)
        try:
            yield from self._execute(flow, receipt.intent, list(receipt.statements), None)
        except (
            GuardViolation,
            Clarify,
            ExecutionFailed,
            sqlite3.DatabaseError,
            TimeoutError,
            LLMError,
        ) as exc:
            yield from self._fail(flow, exc)

    def _remember(self, run: Run) -> None:
        # Feedback needs a server-owned query/SQL pair, not a second copy of every result row.
        applied = [m for m in run.memories if m.used]
        question = run.conversation.resolved_question if run.conversation else run.question
        copy = run.model_copy(
            update={"question": question, "rows": [], "drills": [], "memories": applied}, deep=True
        )
        self.receipts.save(Receipt(copy))

    @staticmethod
    def _term_plan(question: str, term: str, metric_id: str) -> Grounding:
        # A term transfers a reviewed definition, never date/region filters or raw SQL.
        try:
            expanded = expand(question, term, metric_id)
        except GuardViolation:
            raise
        except ValueError as exc:
            raise Clarify(str(exc)) from exc
        remaining = question.replace(term, "")
        ordinary = ground(remaining, [], allow_unknown=True)
        if ordinary.intent is not None or SUPPORTED_METRICS.intersection(literal_metrics(question)):
            raise Clarify("问题中另有明确指标，请每次只使用一个团队叫法。")
        data = ground(expanded, [])
        if not data.intent or data.intent.metric != metric_id:
            raise Clarify("当前分组或筛选与团队口径不兼容，请核对问题。")
        return data

    def feedback(self, feedback: Feedback) -> Experience:
        result = self.receipts.get(feedback.run_id).run
        if result.conversation and result.conversation.compare_tests:
            raise ValueError("含测试账号的模拟对照不能写入长期记忆。")
        if result.audit and result.audit.code == "scope_choice":
            raise ValueError("请先明确统计范围，再对选定后的查询结果提交反馈。")
        if result.status not in {"completed", "clarify"}:
            raise ValueError("仅已执行的分析或待补充口径的问题可接收反馈。")
        if feedback.kind == "like" and (result.status != "completed" or feedback.sql is not None):
            raise ValueError("点赞只保存本次已执行的 SQL。")
        sql = feedback.sql.strip() if feedback.sql is not None else result.sql
        term, metric = feedback.term.strip(), feedback.metric_id.strip()
        try:
            if any(
                self.llm.contains_credential(value) for value in (sql, feedback.note, term, metric)
            ):
                raise GuardViolation("pii", "private_value", "请移除反馈中的私密信息或访问凭据。")
            if term or metric:
                if any(m.used and m.term for m in result.memories):
                    raise ValueError("这次问数已使用团队叫法，请先移除绑定并重新问数后再确认。")
                if feedback.kind != "correction" or result.model in {
                    "cohort-analysis",
                    "sqlite-readonly",
                }:
                    raise ValueError("仅可为单项业务问数确认团队叫法。")
                if feedback.sql is not None:
                    raise ValueError("团队叫法按正式口径重新编译，请不要同时指定 SQL。")
                data = self._term_plan(result.question, term, metric)
                if data.intent.attribution:
                    raise ValueError("请在单指标问数中确认团队叫法。")
                sql = compile_sql(data.intent, data.context)
            elif not sql or (
                feedback.kind == "correction" and not feedback.note.strip() and sql == result.sql
            ):
                raise ValueError("请补充更正后的 SQL 或口径说明。")
            safe = guard_sql(sql)
            if result.model == "cohort-analysis" and safe != result.sql:
                raise ValueError("归因查询需与所有下钻保持一致，请保留原 SQL 并修改口径备注。")
            if result.contract_audit and not term and safe != result.sql:
                rows = review_rows(self.warehouse, result.question, safe, result.contract_audit)
            else:
                rows = execute_readonly(self.warehouse, safe)
            if not rows or not any(value is not None for row in rows for value in row.values()):
                raise ValueError("修订查询未得到数据，未写入记忆。")
            # A term can compile into a multi-statement attribution plan. Its executor
            # name changes, but its reviewed definition still owns the feedback.
            binding = next((m for m in result.memories if m.used and m.term), None)
            if binding is not None and not term:
                if safe != result.sql:
                    raise ValueError("请先移除团队叫法绑定，再提供自定义 SQL。")
                stored = self.memory.annotate_binding(
                    binding, feedback.note if feedback.kind == "correction" else None
                )
            else:
                stored = self.memory.save(
                    result.question,
                    safe,
                    feedback.note,
                    feedback.kind,
                    term=term,
                    metric_id=metric,
                    observed=next((m for m in result.memories if m.used and not m.term), None),
                    keep_sql=not term and safe == result.sql,
                )
        except GuardViolation as exc:
            self.audit.record(result.id, result.question, "block", exc.layer, exc.code, str(exc))
            raise
        except (ExecutionFailed, Clarify) as exc:
            self.audit.record(
                result.id,
                result.question,
                "error",
                "policy",
                "feedback_contract",
                "修订 SQL 未通过口径与粒度复核。",
            )
            raise ValueError("修订 SQL 未通过口径与粒度复核，请保留原问题的范围。") from exc
        except (sqlite3.DatabaseError, TimeoutError) as exc:
            self.audit.record(
                result.id,
                result.question,
                "error",
                "database",
                "feedback_error",
                "纠偏 SQL 未通过试运行。",
            )
            raise ValueError("纠偏 SQL 未通过试运行，请核对字段和条件。") from exc
        self.audit.record(
            result.id, result.question, "allow", "policy", "feedback", "已验证并保存反馈。"
        )
        return stored

    def stream(self, request: Ask) -> Iterator[Stage | Run]:
        q = request.question.strip()
        result = Run(id=uuid4().hex, question=q, mode=self.llm.mode, model=self.llm.model)
        flow = _Flow(result, perf_counter())
        if request.session_id:
            flow.previous = self.conversations.read(request.session_id)
            result.conversation = trace_for(request.session_id, flow.previous, q)
        try:
            raw = bool(_RAW_SQL.search(q))
            if _PRIVATE_VALUE.search(q) or has_private_value(q) or self.llm.contains_credential(q):
                raise GuardViolation("pii", "private_value", "请移除个人信息或密钥后再提问。")
            if not raw:
                check_prompt(q)
                if not request.session_id and requests_population_comparison(q):
                    result.conversation = trace_for(None, None, q)
            else:
                result.mode, result.model = "local", "sqlite-readonly"
            yield flow.mark(
                "进入本地只读 SQL 审查。" if raw else "已检查输入长度、权限请求和个人信息。"
            )
            if result.conversation and not raw:
                terms = self.memory.search(q) if flow.previous and request.memory else []
                resolved = resolve(
                    result.conversation,
                    flow.previous,
                    reviewed_term=any(m.term and m.term in q for m in terms),
                )
                check_prompt(resolved)
            data, reviewed = self._context(result, request.memory, raw)
            if result.conversation and data.intent:
                bind(result.conversation, flow.previous, data.intent)
            if eligible(data.intent) and not (
                result.conversation and result.conversation.compare_tests
            ):
                binding = next((m for m in result.memories if m.used and m.term), None)
                result.contract_audit = ContractAudit(
                    contract=compile_contract(
                        data,
                        result.conversation,
                        binding,
                        previous_review=flow.previous.reviewed_metric if flow.previous else "",
                    )
                )
            detail = f"关联 {len(result.tables)} 张表，绑定 {len(result.metrics)} 条口径。"
            if raw:
                detail = "用户提交了 SQL，跳过模型生成，直接进入语法树审查。"
            elif result.model == "reviewed-term":
                item = next(m for m in result.memories if m.used)
                detail += f" 按「{item.term}」绑定的口径重编译，沿用本次筛选。"
            elif reviewed:
                detail += " 命中已核验的同义提问。"
            elif result.memories:
                detail += " 仅作相似案例参考，不沿用原查询条件。"
            if result.conversation and result.conversation.inherited_slots:
                detail += f" 沿用上轮 {len(result.conversation.inherited_slots)} 个槽位。"
            yield flow.mark(detail)
            statements, rewrite = self._plan(result, data, reviewed)
            preview_failed = False
            if result.contract_audit:
                runner = ContractRunner(self.warehouse, result.contract_audit, result.repairs)
                try:
                    ((title, candidate),) = statements
                    safe = runner.prepare(candidate, rewrite)
                    checked = [(title, safe)]
                    if request.confirm:
                        preview_failed = not runner.preview(safe)
                finally:
                    result.contract_audit = runner.audit
            else:
                checked = [
                    (title, validate_plan(sql, rewrite if idx == 0 else None, result.repairs))
                    for idx, (title, sql) in enumerate(statements)
                ]
            result.sql = checked[0][1]
            message = f"{len(checked)} 条只读 SQL 通过 AST 审查，每条最多 200 行。"
            if request.confirm:
                result.status, result.message = (
                    "pending",
                    "请确认审查过的只读 SQL，确认前不会执行。",
                )
                if preview_failed:
                    result.message = "语义契约未通过。确认只能复核原查询，不能豁免契约或改写 SQL。"
                result.drills = [
                    Drill(title=title, sql=sql, rows=[], chart=Chart(type="table"))
                    for title, sql in checked[1:]
                ]
                result.audit = self.audit.record(
                    result.id, q, "pending", "policy", "approval", message
                )
                stage = flow.mark(message + " 等待人工确认。", "pending")
                self.receipts.save(
                    Receipt(
                        result.model_copy(deep=True), data.intent, tuple(checked), flow.previous
                    )
                )
                yield stage
                yield result
                return
            yield flow.mark(message)
            yield from self._execute(flow, data.intent, checked, rewrite)
        except (
            GuardViolation,
            Clarify,
            ExecutionFailed,
            sqlite3.DatabaseError,
            TimeoutError,
            LLMError,
        ) as exc:
            yield from self._fail(flow, exc)

    def _context(
        self, result: Run, use_memory: bool, raw: bool
    ) -> tuple[Grounding, Experience | None]:
        q = result.conversation.resolved_question if result.conversation else result.question
        if use_memory and not raw:
            result.memories = self.memory.search(q)
        matches = [m for m in result.memories if m.term and m.term in q]
        if len(matches) > 1:
            raise Clarify("问题中包含多个团队叫法，请分开查询。")
        reviewed = next(
            (m for m in result.memories if not m.term and conservative_match(q, m)), None
        )
        if matches:
            item = matches[0]
            data = self._term_plan(q, item.term, item.metric_id)
            result.model, result.mode = "reviewed-term", "local"
            item.used = True
            reviewed = None
        else:
            data = ground(
                q,
                result.memories,
                variant="direct" if raw else "full",
                allow_unknown=bool(reviewed) or raw or self.llm.mode == "remote",
            )
        result.tables = list(data.context.tables)
        result.metrics, result.prompt_tokens, result.full_tokens = (
            data.evidence,
            data.tokens,
            data.full_tokens,
        )
        if raw:
            result.prompt_tokens, result.full_tokens = 0, 0
            result.tables = []
            if data.intent is not None:
                from dataclasses import replace

                data = replace(data, intent=None)
        if data.intent:
            result.metric_id = data.intent.metric
            result.period = data.intent.scope
            result.dimension = data.intent.dimension
        return data, reviewed

    def _plan(
        self,
        result: Run,
        data: Grounding,
        reviewed: Experience | None,
    ) -> tuple[list[tuple[str, str]], Rewrite | None]:
        q = result.conversation.resolved_question if result.conversation else result.question
        intent = data.intent
        if _RAW_SQL.search(result.question):
            return [("用户 SQL", q)], None
        if result.conversation and result.conversation.compare_tests:
            if not intent:
                raise Clarify("请先指定要对照的订单指标。")
            result.model, result.mode = "population-comparison", "local"
            result.tables = ["users", "orders", "refunds"]
            return [("测试账号模拟对照", population_query(intent))], None
        if intent and intent.attribution:
            # Accounting drills are fixed, reconciled operations, also in connected mode.
            plans = [*attribution_queries(intent), trend_query(intent)]
            if reviewed and guard_sql(plans[0][1]) == reviewed.sql:
                reviewed.used = True
                plans[0] = (plans[0][0], reviewed.sql)
            result.model, result.mode = "cohort-analysis", "local"
            return plans, None
        if reviewed:
            reviewed.used = True
            result.model, result.mode = "reviewed-sql", "local"
            return [("审核记忆", reviewed.sql)], None
        if intent and not result.contract_audit and result.model != "reviewed-term":
            # A provider must not invent unsupported multi-series or cohort plans.
            result.mode, result.model = "local", "deterministic-sql"
        if result.mode == "remote" and result.model != "reviewed-term":

            def remote_rewrite(sql: str, diagnostic: str, attempt: int) -> str:
                return self.llm.generate(q, data.prompt, previous_sql=sql, error=diagnostic)

            return [("模型查询", self.llm.generate(q, data.prompt))], remote_rewrite
        if not intent:
            raise Clarify("请给出指标或分析目标。")
        sql = compile_sql(intent, data.context)

        rewrite = template_rewriter(lambda: compile_sql(intent, data.context))
        return [("指标查询", sql)], rewrite

    def _execute(
        self,
        flow: _Flow,
        intent: Intent | None,
        plans: list[tuple[str, str]],
        rewrite: Rewrite | None,
    ) -> Iterator[Stage | Run]:
        from backend.analysis import analyze, describe_drill
        from backend.analysis.summary import LAST_COHORT

        run = flow.result
        if run.contract_audit:
            runner = ContractRunner(self.warehouse, run.contract_audit, run.repairs)
            try:
                outcome = run_with_repair(self.warehouse, plans[0][1], rewrite, semantic=runner)
            finally:
                run.contract_audit = runner.audit
        else:
            outcome = run_with_repair(self.warehouse, plans[0][1], rewrite, prior=run.repairs)
        run.sql, run.rows, run.repairs = outcome.sql, outcome.rows, outcome.repairs
        run.truncated = len(run.rows) >= 200
        additional = [
            (title, sql, execute_readonly(self.warehouse, sql)) for title, sql in plans[1:]
        ]
        detail = f"SQLite 返回 {len(run.rows)} 行主结果与 {len(additional)} 组下钻。"
        if run.repairs:
            detail += f" 共改写 {len(run.repairs)} 次，每次重新审查。"
        # A client can disconnect after any frame. Persist completed reads
        # before handing control to the stream consumer, even for an empty result.
        run.audit = self.audit.record(
            run.id,
            run.question,
            "allow",
            "database",
            "readonly",
            "只读连接、字段授权与执行预算检查通过。",
        )
        yield flow.mark(detail)
        for title, sql, rows in additional:
            chart, insight = describe_drill(title, rows)
            run.drills.append(Drill(title=title, sql=sql, rows=rows, chart=chart, insight=insight))
        if run.model == "population-comparison" and intent and run.rows:
            from backend.analysis.population import compare_population

            run.analysis = compare_population(intent, run.rows)
        else:
            run.analysis = analyze(intent, run.rows, run.drills)
        if not run.rows:
            run.status = "empty"
            run.message = "当前条件下没有可用记录，已保留原筛选范围。"
            if run.contract_audit and any(
                p.kind == "baseline" and p.state == "empty"
                for p in run.contract_audit.attempts[-1].probes
            ):
                run.message = "该时间窗没有源数据，不能据此认定业务量为零。已保留原筛选范围。"
                run.analysis.summary = run.message
            if intent and intent.metric == "retention" and intent.start > LAST_COHORT.isoformat():
                run.message = (
                    f"注册批次尚无完整次月，最晚可查看 {LAST_COHORT:%Y 年 %m 月} 的注册用户。"
                )
                run.analysis.summary = run.message
        stage = flow.mark("已完成数值校验和图表推荐。" if run.rows else run.message)
        if run.status == "completed":
            if run.conversation and intent:
                self.conversations.commit(run.conversation, flow.previous, intent, run)
            self._remember(run)
        yield stage
        yield run

    def _fail(self, flow: _Flow, exc: Exception) -> Iterator[Stage | Run]:
        result = flow.result
        status, decision, layer, code = "error", "error", "database", "database_error"
        message = "查询暂时无法执行，请核对筛选条件或重试。"
        if isinstance(exc, GuardViolation):
            status, decision, layer, code, message = (
                "blocked",
                "block",
                exc.layer,
                exc.code,
                str(exc),
            )
        elif isinstance(exc, Clarify):
            if isinstance(exc, ChoiceRequired):
                result.alternatives = alternatives(result.question)
            status, decision, layer, code, message = (
                "clarify",
                "clarify",
                "policy",
                "scope_choice" if isinstance(exc, ChoiceRequired) else "clarify",
                str(exc),
            )
        elif isinstance(exc, ExecutionFailed):
            result.repairs, code, message = exc.repairs, "execution_failed", str(exc)
        elif isinstance(exc, TimeoutError):
            code, message = "timeout", "下钻查询超时，未返回不完整的归因结果。"
        elif isinstance(exc, LLMError):
            layer, code, message = "model", exc.code, str(exc)
        result.audit = self.audit.record(result.id, result.question, decision, layer, code, message)
        result.status, result.message = status, message
        if status == "error":
            result.rows, result.drills = [], []
        if status == "blocked":
            result.question = REDACTED
            result.contract_audit = None
            if result.conversation:
                result.conversation = trace_for(
                    result.conversation.session_id, flow.previous, REDACTED
                )
            result.sql, result.rows, result.memories, result.drills = "", [], [], []
        stage = flow.mark(message, status)
        if status == "clarify":
            self._remember(result)
        yield stage
        yield result
