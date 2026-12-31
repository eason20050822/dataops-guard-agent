"""Compile trusted glossary and slot data before any SQL is generated.

No benchmark, reference query, user-supplied SQL or feedback note is an input.
Profiles describe obligations, not an executable plan.
"""

from datetime import date

from backend.agent.filters import reason_condition
from backend.agent.grounding import Grounding
from backend.agent.intent import Clarify, Intent
from backend.agent.planner import (
    CAMPAIGNS,
    ITEMS,
    TICKETS,
    TRAFFIC,
    required_tables,
)
from backend.agent.planner import _validate as validate_slots
from backend.contracts.measures import SPEND_CENTS, VALID, measures
from backend.contracts.models import Requirement, SemanticContract
from backend.guardrails.policy import PRIVATE_COLUMNS, TABLES
from backend.models import ConversationTrace, Experience
from backend.semantic_layer.catalog import by_id

REDUCED = frozenset({"repeat_rate", "high_value", "campaign_roi"})
TIME_GROUPS = frozenset({"月份", "日期", "年份", "季度"})
VALID_METRICS = frozenset({"valid_orders", "valid_gmv", "valid_aov", "repeat_rate"})


def _grain(i: Intent) -> tuple[str, ...]:
    if i.metric in TRAFFIC:
        return ("daily_traffic.traffic_date", "daily_traffic.region", "daily_traffic.channel")
    if i.metric in ITEMS:
        return ("order_items.item_id",)
    if i.metric in TICKETS - {"ticket_rate"}:
        return ("support_tickets.ticket_id",)
    if i.metric in CAMPAIGNS:
        return ("campaigns.campaign_id",)
    if i.metric in {"retention", "new_users"}:
        return ("users.user_id",)
    return ("orders.order_id",)


def _scope(i: Intent) -> tuple[str, str]:
    if i.metric in TRAFFIC:
        return "daily_traffic.traffic_date", "daily_traffic"
    if i.metric in CAMPAIGNS:
        return "campaigns.start_date", "campaigns"
    if i.metric in {"retention", "new_users"}:
        return "users.signup_date", "users"
    if i.ticket_date:
        return "support_tickets.created_at", "users"
    if i.settlement:
        return "refunds.refund_date", "users"
    return "orders.order_date", "users"


def _group(name: str, field: str, owner: str) -> tuple[str, ...]:
    expressions = {
        "月份": (f"SUBSTR({field}, 1, 7)", f"STRFTIME('%Y-%m', {field})"),
        "年份": (f"SUBSTR({field}, 1, 4)", f"STRFTIME('%Y', {field})"),
        "季度": (f"SUBSTR({field},1,4) || ' Q' || ((CAST(SUBSTR({field},6,2) AS INTEGER)-1)/3+1)",),
        "日期": (field, f"DATE({field})", f"STRFTIME('%Y-%m-%d', {field})"),
        "区域": (f"{owner}.region",),
        "渠道": (f"{owner}.channel",),
        "商品": ("products.product_name",),
        "SKU": ("products.sku",),
        "品类": ("products.category",),
        "批次": ("order_items.batch_no",),
        "原因": ("refunds.reason",),
        "工单类型": ("support_tickets.category",),
        "活动": ("campaigns.name",),
    }
    if name not in expressions:
        raise Clarify("无法核验该分组的来源。")
    return expressions[name]


def _preserve(i: Intent, tables: set[str]) -> tuple[str, ...]:
    """Right-hand tables that must not filter out an unmatched fact."""
    preserve = []
    if "refunds" in tables and not (
        i.reason
        or i.dimension == "原因"
        or i.settlement
        or i.refund_kind
        or i.cohort == "部分退款订单"
        or (i.bound and i.bound.field == "退款金额")
    ):
        preserve.append("refunds")
    if i.metric == "ticket_rate":
        preserve.append("support_tickets")
    if i.metric == "retention":
        preserve.append("orders")
    if i.metric == "campaign_roi":
        preserve.append("ledger")
    return tuple(preserve)


def eligible(i: Intent | None) -> bool:
    """Complex compiled multi-series and cohort plans have separate accounting checks."""
    return bool(
        i
        and not (i.attribution or i.comparison or i.series or i.exclusive)
        and i.cohort in {"", "本期注册客户", "部分退款订单"}
    )


def compile_contract(
    data: Grounding,
    trace: ConversationTrace | None = None,
    reviewed: Experience | None = None,
    *,
    previous_review: str = "",
) -> SemanticContract:
    i = data.intent
    if not i or not eligible(i) or (trace and trace.compare_tests):
        raise Clarify("请用已定义的单指标及其筛选条件进行语义审计。")
    validate_slots(i)
    evidence = tuple(item.id for item in data.evidence)
    if i.metric not in evidence or i.metric not in data.context.rules:
        raise Clarify("未绑定指标定义，无法确认业务契约。")
    if reviewed and reviewed.term and (not reviewed.used or reviewed.metric_id != i.metric):
        raise Clarify("团队口径尚未确认，或与本轮指标冲突。")
    if date.fromisoformat(i.start) > date.fromisoformat(i.end):
        raise Clarify("请检查时间范围。")
    field, owner = _scope(i)
    m = i.metric
    required = set(required_tables(i))
    if m == "campaign_spend":
        required = {"campaigns"}
    if not required.issubset(data.context.tables):
        raise Clarify("检索表缺失，无法核验表关联。")
    allowed = required.copy()
    if (
        m in ITEMS
        and i.dimension not in {"商品", "SKU", "品类"}
        and not (i.sku or i.category or m in {"gross_profit", "margin_rate"})
    ):
        required.discard("products")
    rules = []

    def add(key: str, clause: str, label: str, *choices: str, scope: str = "fact"):
        rules.append(
            Requirement(key=key, clause=clause, label=label, alternatives=choices, scope=scope)
        )

    def predicate(key: str, label: str, *choices: str, scope: str = "fact"):
        add(key, "WHERE", label, *choices, scope=scope)

    time_scope = "outer" if m in CAMPAIGNS else "fact"
    if m == "campaign_spend":
        time_scope = "fact"
    predicate("period", "时间窗", f"{field} BETWEEN '{i.start}' AND '{i.end}'", scope=time_scope)
    if i.months:
        predicate("months", "指定月份", i.months.predicate(i.start, i.end, field))
    if i.day_class:
        op = "IN" if i.day_class == "周六日" else "NOT IN"
        predicate("weekday", "自然星期", f"STRFTIME('%w', {field}) {op} ('0','6')")
    if i.bound:
        expr = i.bound.condition(m)
        for alias, table in (("r", "refunds"), ("o", "orders"), ("t", "support_tickets")):
            expr = expr.replace(f"({alias}.", f"({table}.")
        predicate("threshold", "单笔门槛", expr)
    if "users" in required:
        predicate(
            "official",
            "剔除测试账号",
            "users.is_test = 0",
            "users.is_test = FALSE",
            "NOT users.is_test",
        )
    if "orders" in required and m != "cancel_rate":
        if m == "retention":
            add("paid", "ON", "次月支付限定", "orders.status = 'paid'")
        else:
            predicate("paid", "已支付订单", "orders.status = 'paid'")
    if i.region:
        predicate("region", "区域", f"{owner}.region = '{i.region}'", scope=time_scope)
    if i.channel:
        predicate("channel", "渠道", f"{owner}.channel = '{i.channel}'", scope=time_scope)
    if i.cohort == "本期注册客户":
        predicate("signed_up", "同期注册", f"users.signup_date BETWEEN '{i.start}' AND '{i.end}'")
    if i.cohort == "部分退款订单":
        predicate("positive_refund", "有退款", "refunds.amount > 0")
        predicate("partial_refund", "未全退", "refunds.amount < orders.paid_amount")
    if m in VALID_METRICS:
        predicate(
            "valid",
            "排除全额退款，保留部分退款和未退款订单",
            VALID,
            "refunds.amount IS NULL OR refunds.amount < orders.paid_amount",
            "refunds.refund_id IS NULL OR refunds.amount < orders.paid_amount",
            "refunds.order_id IS NULL OR refunds.amount < orders.paid_amount",
        )
    if i.refund_kind:
        op = ">=" if i.refund_kind == "全额退款" else "<"
        predicate("refund_kind", "退款范围", f"refunds.amount {op} orders.paid_amount")
    if i.reason:
        predicate("reason", "退款原因", reason_condition(i.reason, prompt=True))
    if i.dimension == "原因":
        predicate(
            "has_refund",
            "排除未退款订单",
            "refunds.refund_id IS NOT NULL",
            "refunds.reason IS NOT NULL",
        )
    if i.ticket_type:
        predicate("ticket_type", "工单类别", f"support_tickets.category = '{i.ticket_type}'")
    for key, label, column, value in (
        ("category", "品类", "products.category", i.category),
        ("sku", "商品", "products.sku", i.sku),
        ("batch", "批次", "order_items.batch_no", i.batch),
    ):
        if value:
            predicate(key, label, f"{column} = '{value}'")
    if m == "retention":
        predicate("mature", "仅完整次月", "users.signup_date < '2025-12-01'")
        for key, op, months in (("next", ">=", 1), ("until", "<", 2)):
            add(
                key,
                "ON",
                "自然次月边界",
                *(
                    f"orders.order_date {op} DATE(users.signup_date,'start of month','+{months} {unit}')"
                    for unit in ("month", "months")
                ),
            )
    if m in {"high_value", "repeat_rate"}:
        if m == "high_value":
            add("reduce", "SELECT", "先按买家汇总到分", SPEND_CENTS)
            predicate("minimum", "消费达到门槛", "ledger.spent >= 200000", scope="outer")
        else:
            add("reduce", "SELECT", "先按买家数有效单", "COUNT(*)", "COUNT(orders.order_id)")
    if m == "campaign_roi":
        add("reduce", "SELECT", "先按活动汇总实付", "SUM(orders.paid_amount)")
    if i.dimension:
        add(
            "dimension",
            "GROUP BY",
            i.dimension,
            *_group(i.dimension, field, owner),
            scope=time_scope,
        )
    add(
        "measure", "SELECT", by_id(m).title, *measures(m), scope="outer" if m in REDUCED else "fact"
    )
    origin = reviewed.metric_id if reviewed and reviewed.term else ""
    if trace and "metric" in trace.inherited_slots and previous_review == m:
        origin = previous_review
    return SemanticContract(
        metric=m,
        title=by_id(m).title,
        evidence=evidence,
        inherited=tuple(trace.inherited_slots) if trace else (),
        reviewed_metric=origin,
        grain=_grain(i),
        required_tables=tuple(sorted(required)),
        allowed_tables=tuple(sorted(allowed)),
        forbidden_tables=tuple(sorted(TABLES - allowed)),
        forbidden_columns=tuple(sorted(PRIVATE_COLUMNS)),
        window_column=field,
        start=i.start,
        end=i.end,
        dimension=i.dimension,
        limit=i.limit,
        ascending=i.ascending,
        preserve=_preserve(i, required),
        line_scope=m not in ITEMS and bool(i.sku or i.category or i.batch),
        requirements=tuple(rules),
    )
