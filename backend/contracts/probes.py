"""Small read-only counterfactuals. No arbitrary identifier or row reaches the model."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from sqlglot import exp

from backend.agent import healing
from backend.agent.filters import BATCHES, REASONS, TICKET_TYPES
from backend.contracts.expressions import invalid_calendar_literal, sql
from backend.contracts.models import Probe, SemanticContract
from backend.contracts.verifier import Verdict
from backend.guardrails import GuardViolation, execute_readonly, guard_sql
from backend.warehouse.generator import CHANNELS, PRODUCTS, REGIONS

PROBE_TIMEOUT_MS = 600
# The database can narrow this set but never add values to a repair prompt.
_ENUMS = {
    "orders.status": ("paid", "cancelled"),
    "users.region": REGIONS,
    "users.channel": CHANNELS,
    "campaigns.channel": CHANNELS,
    "daily_traffic.region": REGIONS,
    "daily_traffic.channel": CHANNELS,
    "products.category": tuple(sorted({item[2] for item in PRODUCTS})),
    "products.sku": tuple(sorted({item[0] for item in PRODUCTS})),
    "order_items.batch_no": tuple(sorted(BATCHES)),
    "refunds.reason": REASONS,
    "support_tickets.category": TICKET_TYPES,
}
_DATES = frozenset(
    {
        "orders.order_date",
        "users.signup_date",
        "campaigns.start_date",
        "refunds.refund_date",
        "support_tickets.created_at",
        "daily_traffic.traffic_date",
    }
)


def _ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 3)


def count_sql(verdict: Verdict, c: SemanticContract) -> tuple[str, bool]:
    """Retain the real FROM/ON/WHERE/CTEs. Count *before* GROUP, ORDER and LIMIT."""
    if not verdict.passed:
        raise ValueError("Only a verified plan may supply a count probe")
    block = verdict.plan.outer if c.metric == "campaign_roi" else verdict.plan.fact
    source = block.tree.copy()
    for key in ("group", "having", "order", "limit", "offset", "distinct"):
        source.set(key, None)
    has_join = bool(source.args.get("joins"))
    rows = exp.Count(this=exp.Star()).as_("joined_rows")
    columns = [rows]
    if has_join:
        if len(c.grain) != 1:
            # Composite traffic keys have no approved join. Never concatenate
            # composite keys, or measure duplicate amounts instead of row IDs.
            raise ValueError("Join grain is not a single declared key")
        key = block.original(c.grain[0])
        if key is None:
            raise ValueError("Missing probe grain")
        columns.append(exp.Count(this=exp.Distinct(expressions=[key])).as_("base_keys"))
    source.set("expressions", columns)
    return guard_sql(sql(source), max_rows=1), has_join


def _coverage(path: Path, c: SemanticContract, *, malformed: bool) -> Probe:
    """Only test calendar coverage, never return data outside the requested slice."""
    start = perf_counter()
    field = c.window_column
    if field not in _DATES:
        raise ValueError("Unregistered calendar column")
    table, column = field.split(".")
    # A coarse existence flag on a public calendar, never a relaxed amount.
    q = (
        exp.select("1")
        .from_(table)
        .where(
            exp.Between(
                this=exp.column(column),
                low=exp.Literal.string(c.start),
                high=exp.Literal.string(c.end),
            )
        )
    )
    if table == "users":
        q = q.where("is_test = 0")
    exists = bool(execute_readonly(path, sql(q), max_rows=1, timeout_ms=PROBE_TIMEOUT_MS))
    span = f"{field} BETWEEN '{c.start}' AND '{c.end}'"
    if malformed:
        text = "日期格式异常，使用 ISO 日期 " + span
    else:
        text = (
            "日期窗口有覆盖，全部条件下无记录" if exists else "该时间窗无源数据，无法断言业务量为零"
        )
    return Probe(
        kind="date" if malformed else "baseline",
        state="invalid" if malformed else "ok" if exists else "empty",
        detail=text,
        elapsed_ms=_ms(start),
    )


def _enum(path: Path, field: str) -> Probe:
    start = perf_counter()
    table, column = field.split(".")
    choices = tuple(_ENUMS[field])
    q = exp.select(exp.column(column).as_("choice")).distinct().from_(table)
    if table == "users":
        q = q.where("is_test = 0")
    values = execute_readonly(
        path, sql(q), max_rows=min(64, len(choices) + 1), timeout_ms=PROBE_TIMEOUT_MS
    )
    actual = {v["choice"] for v in values}
    candidates = tuple(v for v in choices if v in actual)[:12]
    return Probe(
        kind="enum",
        state="invalid",
        elapsed_ms=_ms(start),
        candidates=candidates,
        detail=f"{field} 的枚举不在目录中。"
        + ("可选 " + "、".join(candidates) if candidates else "请核对字典。"),
    )


def invalid_values(verdict: Verdict) -> tuple[set[str], bool]:
    """Only inspect literals directly compared with known public fact fields."""
    enums = set()
    malformed = False
    for block in verdict.plan.blocks:
        for condition in [*block.predicates, *block.on]:
            if not isinstance(
                condition, (exp.EQ, exp.In, exp.Between, exp.GTE, exp.GT, exp.LT, exp.LTE)
            ):
                continue
            columns = list(condition.find_all(exp.Column))
            if len(columns) != 1:
                continue
            field = f"{columns[0].table}.{columns[0].name}"
            literals = [v.name for v in condition.find_all(exp.Literal) if v.is_string]
            if field in _ENUMS and any(v not in _ENUMS[field] for v in literals):
                enums.add(field)
            if field in _DATES and any(invalid_calendar_literal(v) for v in literals):
                malformed = True
    return enums, malformed


def hints(path: Path, verdict: Verdict, c: SemanticContract) -> tuple[Probe, ...]:
    """Never dispatch a rejected SELECT. These probes use closed schema constants."""
    enums, malformed = invalid_values(verdict)
    found = []
    for field in sorted(enums & {k for k in _ENUMS if k.split(".")[0] in c.allowed_tables})[:2]:
        found.append(_enum(path, field))
    if malformed:
        found.append(_coverage(path, c, malformed=True))
    return tuple(found)


def cardinality(path: Path, verdict: Verdict, c: SemanticContract) -> Probe:
    start = perf_counter()
    try:
        q, joined = count_sql(verdict, c)
        (row,) = execute_readonly(path, q, max_rows=1, timeout_ms=PROBE_TIMEOUT_MS)
        total = int(row["joined_rows"])
        keys = int(row.get("base_keys", total))
    except (sqlite3.DatabaseError, TimeoutError, ValueError) as exc:
        # A security rejection must never be treated as a repairable database error.
        if isinstance(exc, GuardViolation):
            raise
        return Probe(
            kind="fanout",
            state="inconclusive",
            elapsed_ms=_ms(start),
            detail="探针未能在预算内核实基数，拒绝发布结果。",
        )
    state, text = "ok", "聚合前未发现重复主键" if joined else "单表范围存在记录"
    if not total:
        state, text = "empty", "完整筛选范围没有匹配记录"
    elif total != keys:
        if verdict.invariant and keys:
            state, text = "invariant", "存在重复，已核验该指标按实体去重"
        else:
            state, text = "multiplied", "聚合前事实主键重复，禁止将重复行计入指标"
    return Probe(
        kind="fanout" if joined else "support",
        state=state,
        detail=text,
        elapsed_ms=_ms(start),
        joined=total,
        distinct_keys=keys,
        factor=round(total / keys, 6) if keys else None,
    )


def parallel_read(
    path: Path, verdict: Verdict, c: SemanticContract
) -> tuple[list[dict], tuple[Probe, ...], float]:
    """Two separate read-only connections on the immutable warehouse snapshot.

    The result is private to the caller until both reads succeed. Executor
    shutdown joins the counter even when the business read fails.
    """
    if not verdict.passed:
        raise ValueError("Cannot execute a contract violation")
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="grain") as pool:
        counter = pool.submit(cardinality, path, verdict, c)
        rows = healing.execute_readonly(path, verdict.safe)
        done = perf_counter()
        result = counter.result()
    probes = [result]
    if result.state == "empty":
        probes.append(_coverage(path, c, malformed=False))
    return rows, tuple(probes), _ms(done)
