"""Verify guarded SQLite ASTs. Never infer EX from a contract pass."""

from dataclasses import dataclass

from sqlglot import exp, parse_one

from backend.contracts.compiler import REDUCED, TIME_GROUPS
from backend.contracts.expressions import exact_period, fits, signature, sql
from backend.contracts.models import Change, Check, SemanticContract
from backend.contracts.scopes import Plan, resolve_plan
from backend.guardrails import guard_sql


@dataclass
class Verdict:
    safe: str
    plan: Plan
    checks: tuple[Check, ...]
    changes: tuple[Change, ...]
    invariant: bool

    @property
    def passed(self) -> bool:
        return all(check.state != "fail" for check in self.checks)


def _changes(previous: Verdict | None, plan: Plan, checks: list[Check]) -> tuple[Change, ...]:
    if not previous:
        return ()
    before, after = previous.plan.snapshot(), plan.snapshot()
    satisfied = {check.key for check in previous.checks if check.state == "pass"}
    changes = []
    for clause in dict.fromkeys([*before, *after, *(c.clause for c in checks)]):
        old, new = before.get(clause, set()), after.get(clause, set())
        lost = tuple(
            c.label
            for c in checks
            if c.clause == clause and c.key in satisfied and c.state == "fail"
        )
        if old != new or lost:
            changes.append(
                Change(
                    clause=clause,
                    removed=tuple(sorted(old - new)),
                    added=tuple(sorted(new - old)),
                    lost=lost,
                )
            )
    return tuple(changes)


def _check(key: str, clause: str, label: str, passed: bool, expected: str, seen: str = "") -> Check:
    return Check(
        key=key,
        clause=clause,
        label=label,
        state="pass" if passed else "fail",
        expected=expected,
        observed=seen[:420],
    )


def _sources(c: SemanticContract, plan: Plan) -> list[Check]:
    actual = set().union(*(block.tables for block in plan.blocks)) - {"ledger"}
    errors = [*plan.errors, *(error for b in plan.blocks for error in b.errors)]
    invalid = sorted({error for b in plan.blocks for error in b.unknown})
    left = set().union(*(block.left for block in plan.blocks))
    # A LEFT join made effectively inner by an explicit refund predicate is
    # valid, but optional filters in its ON clause never count as WHERE.
    allowed_left = set(c.preserve) | {"refunds"}
    if c.metric in {"ticket_count", "resolution", "satisfaction"} and any(
        r.key == "ticket_type"
        or "support_tickets.created_at" in r.alternatives[0]
        or (r.key == "threshold" and "support_tickets." in r.alternatives[0])
        for r in c.requirements
    ):
        allowed_left.add("support_tickets")
    if not set(c.preserve) <= left or left - allowed_left:
        errors.append("须保留未匹配事实的左连接，其他表用内连接")
    return [
        _check(
            "tables",
            "FROM",
            "数据来源",
            set(c.required_tables) <= actual <= set(c.allowed_tables),
            ", ".join(c.required_tables),
            ", ".join(sorted(actual)),
        ),
        _check(
            "columns",
            "SELECT",
            "公开列与归属",
            not invalid,
            "仅使用已关联公开字段",
            "；".join(invalid),
        ),
        _check(
            "joins",
            "JOIN",
            "外键与保留侧",
            not errors,
            "外键关联" + ("，须 LEFT JOIN " + ", ".join(c.preserve) if c.preserve else ""),
            "；".join(errors) or "，".join(sorted(plan.snapshot().get("JOIN", ()))),
        ),
    ]


def _filters(c: SemanticContract, plan: Plan) -> list[Check]:
    having = sorted(plan.snapshot().get("HAVING", set()))
    checks = [
        _check(
            "extra_having",
            "HAVING",
            "不额外过滤分组",
            not having,
            "无未约定的 HAVING",
            " AND ".join(having),
        )
    ]
    for scope, block in (("fact", plan.fact), ("outer", plan.outer)):
        if scope == "outer" and plan.outer is plan.fact:
            continue
        for clause, conditions in (("WHERE", block.predicates), ("ON", block.on)):
            recognized = set()
            for r in c.requirements:
                if r.clause != clause or r.scope != scope:
                    continue
                if r.key == "period":
                    indices = exact_period(conditions, c.window_column, c.start, c.end)
                else:
                    indices = {i for i, atom in enumerate(conditions) if fits(atom, r.alternatives)}
                recognized |= indices
                checks.append(
                    _check(
                        r.key,
                        clause,
                        r.label,
                        bool(indices),
                        r.alternatives[0],
                        " AND ".join(sql(conditions[i]) for i in sorted(indices)),
                    )
                )
            extras = [sql(p) for idx, p in enumerate(conditions) if idx not in recognized]
            if conditions or extras:
                checks.append(
                    _check(
                        f"extra_{scope}_{clause}",
                        clause,
                        "无额外筛选",
                        not extras,
                        "不额外扩大或缩小范围",
                        " AND ".join(extras),
                    )
                )
    return checks


def _shape(c: SemanticContract, plan: Plan) -> list[Check]:
    checks = []
    outer = plan.outer
    rules = {r.key: r for r in c.requirements}
    dimension = rules.get("dimension")
    group = dimension.alternatives if dimension else ()
    if dimension and c.metric in {"high_value", "repeat_rate"}:
        group = ("ledger.segment",)
    visible = outer.projection
    group_ok = (
        (
            len(outer.groups) == 1
            and len(visible) == 2
            and fits(outer.groups[0], group)
            and fits(visible[0], group)
        )
        if group
        else not outer.groups
    )
    checks.append(
        _check(
            "dimension",
            "GROUP BY",
            "分组粒度",
            group_ok,
            dimension.alternatives[0] if dimension else "单个汇总值，无分组",
            ", ".join(sql(e) for e in outer.groups) or "无分组",
        )
    )
    if c.metric in REDUCED:
        reduction = rules["reduce"]
        checks.append(
            _check(
                "reduce",
                "SELECT",
                reduction.label,
                plan.fact is not outer
                and not plan.fact.errors
                and any(fits(value, reduction.alternatives) for value in plan.fact.projection),
                reduction.alternatives[0],
                ", ".join(sql(e) for e in plan.fact.projection),
            )
        )
    rule = rules["measure"]
    expr = visible[-1] if visible else None
    correct = (
        len(visible) == (2 if dimension else 1)
        and expr is not None
        and fits(expr, rule.alternatives, rounded=True)
    )
    checks.append(
        _check(
            "measure",
            "SELECT",
            "指标表达式",
            correct,
            rule.alternatives[0],
            ", ".join(sql(e) for e in visible),
        )
    )
    limit = outer.tree.args.get("limit")
    cap = int(limit.expression.name) if limit else 200
    selected = [signature(e) for e in visible]
    order_ok = all(signature(e) in selected for e, _ in outer.order)
    rank = c.limit < 200
    target = f"LIMIT {c.limit}"
    if rank or c.dimension in TIME_GROUPS:
        position = -1 if rank else 0
        desc = rank and not c.ascending
        target = f"按{'度量' if rank else '时间'}{'降序' if desc else '升序'}，{target}"
        order_ok = bool(
            order_ok
            and visible
            and outer.order
            and signature(outer.order[0][0]) == selected[position]
            and outer.order[0][1] == desc
        )
    # A positive cap cannot truncate an ungrouped single aggregate.
    cap_ok = cap == c.limit or (not c.dimension and not rank and cap > 0)
    checks.append(
        _check(
            "rank",
            "ORDER BY",
            "排序与截断",
            cap_ok and order_ok,
            target,
            ", ".join(sql(e) + (" DESC" if desc else " ASC") for e, desc in outer.order)
            + f" LIMIT {cap}",
        )
    )
    return checks


def _insensitive(c: SemanticContract, plan: Plan) -> bool:
    if c.metric == "retention":
        return True
    if c.metric not in {"order_count", "valid_orders", "buyers"} or not plan.outer.projection:
        return False
    return bool(plan.outer.projection[-1].find(exp.Distinct))


def verify_sql(
    sql_text: str, contract: SemanticContract, previous: Verdict | None = None
) -> Verdict:
    """Always apply the security gate first, including direct verifier use."""
    safe = guard_sql(sql_text)
    plan = resolve_plan(parse_one(safe, read="sqlite"), contract)
    checks = [
        *_sources(contract, plan),
        *_filters(contract, plan),
        *_shape(contract, plan),
    ]
    invariant = _insensitive(contract, plan)
    risk = contract.line_scope and not plan.semi and not invariant
    checks.append(
        Check(
            key="grain",
            clause="JOIN",
            label="事实粒度",
            state="warn" if risk else "pass",
            expected=", ".join(contract.grain),
            observed="明细直接关联，须检查主键重复"
            if risk
            else "去重聚合"
            if invariant
            else "按声明键核对",
        )
    )
    return Verdict(safe, plan, tuple(checks), _changes(previous, plan, checks), invariant)
