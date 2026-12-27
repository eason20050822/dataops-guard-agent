"""Local SQLite compiler. Only typed slots, known keys and closed SQL expressions enter a plan."""

from dataclasses import dataclass
from datetime import date

from backend.agent.comparison import aligned_sql
from backend.agent.filters import BATCHES, TICKET_TYPES, reason_condition, reason_values
from backend.agent.intent import Clarify, Intent
from backend.agent.month_selection import MonthSelection
from backend.agent.predicates import Bound
from backend.agent.segment_series import Series
from backend.warehouse.generator import CHANNELS, PRODUCTS, REGIONS

TRAFFIC = {"visits", "visitors", "conversion", "traffic_orders"}
ITEMS = {"units", "item_gmv", "gross_profit", "margin_rate"}
TICKETS = {"resolution", "satisfaction", "ticket_count", "ticket_rate"}
CAMPAIGNS = {"campaign_roi", "campaign_spend"}
REFUNDS = {
    "refund_amount",
    "refund_rate",
    "refund_orders",
    "refund_ratio",
    "full_refunds",
    "full_refund_rate",
    "valid_gmv",
    "valid_orders",
    "net_gmv",
    "valid_aov",
    "repeat_rate",
}
TIME = {"月份", "日期", "季度", "年份"}
# Filter orders through a semi-join instead of multiplying them by matching lines.
ORDER_LINE_SCOPES = {
    "paid_gmv",
    "buyers",
    "order_count",
    "refund_rate",
    "refund_orders",
    "full_refunds",
    "full_refund_rate",
    "shipping_delay",
    "avg_delivery",
}
VALID = "COALESCE(r.amount, 0) < o.paid_amount"
NET = "o.paid_amount - COALESCE(r.amount, 0)"
# Column aliases are also the chart's measure names. Percentages are in percentage points.
EXPRESSIONS = {
    "paid_gmv": ("SUM(o.paid_amount)", "实付GMV"),
    "order_count": ("COUNT(*)", "支付订单数"),
    "buyers": ("COUNT(DISTINCT o.user_id)", "付费用户数"),
    "aov": ("AVG(o.paid_amount)", "客单价"),
    "arppu": ("SUM(o.paid_amount) / NULLIF(COUNT(DISTINCT o.user_id),0)", "人均实付"),
    "refund_amount": ("SUM(COALESCE(r.amount, 0))", "退款金额"),
    "refund_orders": ("COUNT(r.refund_id)", "退款单数"),
    "refund_rate": ("100.0 * COUNT(r.refund_id) / NULLIF(COUNT(*), 0)", "退款率"),
    "refund_ratio": (
        "100.0 * SUM(COALESCE(r.amount,0)) / NULLIF(SUM(o.paid_amount), 0)",
        "金额退款率",
    ),
    "full_refunds": ("SUM(CASE WHEN r.amount >= o.paid_amount THEN 1 ELSE 0 END)", "全额退款单数"),
    "full_refund_rate": (
        "100.0 * AVG(CASE WHEN r.amount >= o.paid_amount THEN 1 ELSE 0 END)",
        "全额退款率",
    ),
    "net_gmv": (f"SUM({NET})", "净GMV"),
    "valid_gmv": ("SUM(o.paid_amount)", "有效GMV"),
    "valid_orders": ("COUNT(*)", "有效订单数"),
    "valid_aov": ("AVG(o.paid_amount)", "有效客单价"),
    "shipping_delay": (
        "100.0 * AVG(CASE WHEN o.delivery_days > 7 THEN 1 ELSE 0 END)",
        "履约延迟率",
    ),
    "avg_delivery": ("AVG(o.delivery_days)", "平均配送天数"),
    "cancel_rate": ("100.0 * AVG(CASE WHEN o.status = 'cancelled' THEN 1 ELSE 0 END)", "取消率"),
    "ticket_count": ("COUNT(t.ticket_id)", "工单数"),
    "ticket_rate": ("100.0 * COUNT(t.ticket_id) / NULLIF(COUNT(*),0)", "工单率"),
    "resolution": ("AVG(t.resolution_hours)", "平均解决时长"),
    "satisfaction": ("AVG(t.satisfaction)", "满意度"),
    "units": ("SUM(i.quantity)", "销量"),
    "item_gmv": ("SUM(i.quantity * i.unit_price)", "商品销售额"),
    "gross_profit": ("SUM(i.quantity * (i.unit_price - p.unit_cost))", "商品毛利"),
    "margin_rate": (
        "100.0 * SUM(i.quantity*(i.unit_price-p.unit_cost)) / NULLIF(SUM(i.quantity*i.unit_price),0)",
        "毛利率",
    ),
    "new_users": ("COUNT(*)", "新增用户数"),
    "visits": ("SUM(d.visits)", "访问量"),
    "visitors": ("SUM(d.visitors)", "访客人次"),
    "traffic_orders": ("SUM(d.conversions)", "转化订单数"),
    "conversion": ("100.0 * SUM(d.conversions) / NULLIF(SUM(d.visitors),0)", "转化率"),
}


@dataclass(frozen=True)
class Context:
    """Which link and metric evidence was supplied to the deterministic generator."""

    tables: tuple[str, ...]
    rules: frozenset[str]
    linked: bool = True


def required_tables(i: Intent) -> list[str]:
    m = i.metric
    if m in TRAFFIC:
        return ["daily_traffic"]
    if m == "new_users":
        return ["users"]
    result = ["orders", "users"]
    if i.attribution or m in REFUNDS or i.cohort in {"本期复购买家", "部分退款订单"}:
        result.append("refunds")
    needs_batch = i.attribution and m != "order_count"
    if needs_batch or m in ITEMS or i.sku or i.batch or i.category:
        result.append("order_items")
        if needs_batch or m in ITEMS or i.sku or i.category:
            result.append("products")
    if m in TICKETS:
        result.append("support_tickets")
    if m in CAMPAIGNS or i.dimension == "活动":
        result.append("campaigns")
    return result


def _validate(i: Intent):
    if i.series is not None:
        if (
            type(i.series) is not Series
            or i.attribution
            or i.comparison
            or i.dimension not in TIME
            or i.limit != 200
            or i.metric not in EXPRESSIONS
            or (i.series.axis == "区域" and i.region)
            or (i.series.axis == "渠道" and i.channel)
        ):
            raise Clarify("该指标或分组不支持并排对照，请按时间分组查看单个基础指标。")
        i.series.validate()
    if i.months is not None:
        if (
            type(i.months) is not MonthSelection
            or i.attribution
            or i.comparison
            or i.cohort
            or i.dimension in {"季度", "年份"}
            or i.metric in CAMPAIGNS | {"retention", "high_value"}
        ):
            raise Clarify("此指标需要完整且连续的时间窗口，请移除月份筛选。")
        i.months.chosen(i.start, i.end)
    if i.bound is not None:
        if type(i.bound) is not Bound or i.attribution or i.cohort:
            raise Clarify("自定义阈值只支持单一计数查询。")
        i.bound.check(i.metric)
    if i.day_class not in {"", "周一至周五", "周六日"} or (
        i.day_class
        and (
            i.attribution
            or i.cohort
            or i.metric in CAMPAIGNS | {"repeat_rate", "retention", "high_value"}
        )
    ):
        raise Clarify("周末筛选仅支持明细事实汇总，请移除跨期客群或归因条件。")
    for value, allowed in (
        (i.region, REGIONS),
        (i.channel, CHANNELS),
        (i.category, tuple(row[2] for row in PRODUCTS)),
        (i.sku, tuple(row[0] for row in PRODUCTS)),
        (i.batch, BATCHES),
        (i.ticket_type, TICKET_TYPES),
    ):
        if value and value not in allowed:
            raise Clarify("筛选条件在当前快照中不存在。")
    if not 1 <= i.limit <= 200 or type(i.limit) is not int:
        raise Clarify("请使用 1 到 200 的整数行数。")
    for value in (i.start, i.end):
        if date.fromisoformat(value).isoformat() != value:
            raise Clarify("日期格式应为 YYYY-MM-DD。")
    if i.refund_kind not in ("", "全额退款", "部分退款") or type(i.settlement) is not bool:
        raise Clarify("不支持该退款条件。")
    if (i.refund_kind or i.settlement) and i.metric not in {
        "refund_amount",
        "refund_orders",
        "full_refunds",
    }:
        raise Clarify("退款日和退款类型仅支持退款金额和退款单量。")
    has_lines = bool(i.sku or i.batch or i.category)
    if has_lines and i.metric not in ITEMS | ORDER_LINE_SCOPES:
        raise Clarify(
            "明细筛选支持商品指标、含该商品的整单实付、支付人数、订单数、退款率和配送表现。"
        )
    if type(i.exclusive) is not bool or (
        i.exclusive and (not has_lines or i.metric not in ORDER_LINE_SCOPES)
    ):
        raise Clarify("仅含指定商品按整单统计，请指定商品和一个订单指标。")
    if i.cohort not in {
        "",
        "本期注册客户",
        "本期复购买家",
        "仓内首笔支付订单",
        "本期首购买家",
        "部分退款订单",
    }:
        raise Clarify("请选择已定义的订单或客户群体。")
    if i.cohort in {"仓内首笔支付订单", "本期首购买家", "部分退款订单"} and i.metric not in {
        "paid_gmv",
        "order_count",
        "aov",
        "net_gmv",
    }:
        raise Clarify("该群体支持支付订单数、客单价、实付和净 GMV。")
    if i.cohort and (
        i.metric
        not in {
            "paid_gmv",
            "net_gmv",
            "valid_gmv",
            "aov",
            "order_count",
            "valid_orders",
            "valid_aov",
        }
        or i.attribution
        or i.comparison
        or has_lines
    ):
        raise Clarify(
            "客户群按本期整体确定，支持查看实付、有效或净 GMV、客单价和订单数，暂不叠加商品筛选和跨期比较。"
        )
    if i.reason != "":
        reason_values(i.reason)
        if i.metric not in {"refund_amount", "refund_orders", "full_refunds"}:
            raise Clarify("按原因筛选仅支持退款金额和退款单量。")
    if type(i.ticket_date) is not bool or (
        (i.ticket_type or i.ticket_date) and i.metric not in TICKETS - {"ticket_rate"}
    ):
        raise Clarify("按工单日期或类型选择仅支持工单数、解决时长和满意度。")
    if i.sku and i.category and (i.sku, i.category) not in {(row[0], row[2]) for row in PRODUCTS}:
        raise Clarify("该 SKU 不属于指定品类，请核对商品目录。")


def _dimension(i: Intent, day: str, owner: str) -> str:
    dim = i.dimension
    if not dim:
        return ""
    time = {
        "年份": f"SUBSTR({day}, 1, 4)",
        "月份": f"SUBSTR({day}, 1, 7)",
        "日期": day,
        "季度": f"SUBSTR({day},1,4) || ' Q' || ((CAST(SUBSTR({day},6,2) AS INTEGER)-1)/3+1)",
    }
    choices = {**time, "区域": f"{owner}.region", "渠道": f"{owner}.channel"}
    if i.metric in ITEMS:
        choices.update(
            {"品类": "p.category", "SKU": "p.sku", "商品": "p.product_name", "批次": "i.batch_no"}
        )
    if i.metric in {"refund_amount", "refund_orders"}:
        choices["原因"] = "r.reason"
    if i.metric in TICKETS - {"ticket_rate"}:
        choices["工单类型"] = "t.category"
    if i.metric not in TRAFFIC | {"new_users", "retention", "high_value", "repeat_rate"}:
        choices["活动"] = "c.name"
    if dim not in choices:
        raise Clarify("该指标与所选维度粒度不同，请改用区域、渠道或月份。")
    return choices[dim]


def _filters(i: Intent, day: str, owner: str, linked: bool) -> list[str]:
    where = [f"{day} BETWEEN '{i.start}' AND '{i.end}'"]
    if i.months is not None:
        where.append(i.months.predicate(i.start, i.end, day))
    if i.day_class:
        included = "IN" if i.day_class == "周六日" else "NOT IN"
        where.append(f"STRFTIME('%w', {day}) {included} ('0', '6')")
    if i.bound is not None:
        where.append(i.bound.condition(i.metric))
    if owner == "u" and linked:
        where.append("u.is_test = 0")
    if i.region:
        where.append(f"{owner}.region = '{i.region}'")
    if i.channel:
        where.append(f"{owner}.channel = '{i.channel}'")
    if i.cohort == "部分退款订单":
        where.append("r.amount > 0 AND r.amount < o.paid_amount")
    if i.cohort in {"仓内首笔支付订单", "本期首购买家"}:
        # Do not restrict the predecessor lookup to this period. A same-day
        # tie is resolved by order_id, including orders subsequently refunded.
        cutoff = (
            "(b.order_date < o.order_date OR (b.order_date = o.order_date AND b.order_id < o.order_id))"
            if i.cohort == "仓内首笔支付订单"
            else f"b.order_date < '{i.start}'"
        )
        where.append(
            "NOT EXISTS (SELECT 1 FROM orders b WHERE b.user_id = o.user_id "
            f"AND b.status='paid' AND {cutoff})"
        )
    if i.cohort == "本期注册客户":
        where.append(f"u.signup_date BETWEEN '{i.start}' AND '{i.end}'")
    if i.cohort == "本期复购买家":
        # Assign the cohort once for the full period. Only then aggregate the
        # requested metric (which may include partially refunded amounts).
        where.append(
            f"o.user_id IN (SELECT b.user_id FROM orders b "
            f"LEFT JOIN refunds x ON x.order_id = b.order_id "
            f"WHERE b.status = 'paid' AND b.order_date BETWEEN '{i.start}' AND '{i.end}' "
            f"AND COALESCE(x.amount, 0) < b.paid_amount "
            f"GROUP BY b.user_id HAVING COUNT(*) >= 2)"
        )
    if i.metric in ITEMS:
        if i.category:
            where.append(f"p.category = '{i.category}'")
        if i.sku:
            where.append(f"p.sku = '{i.sku}'")
        if i.batch:
            where.append(f"i.batch_no = '{i.batch}'")
    elif i.sku or i.batch or i.category:
        lines = "order_items i"
        filters = []
        if i.sku or i.category:
            lines += " JOIN products p ON p.product_id = i.product_id"
        if i.sku:
            filters.append(f"p.sku = '{i.sku}'")
        if i.category:
            filters.append(f"p.category = '{i.category}'")
        if i.batch:
            filters.append(f"i.batch_no = '{i.batch}'")
        selector = " AND ".join(filters)
        matching = f"SELECT 1 FROM {lines} WHERE i.order_id = o.order_id"
        where.append(f"EXISTS ({matching} AND {selector})")
        if i.exclusive:
            where.append(f"NOT EXISTS ({matching} AND NOT ({selector}))")
    if i.reason:
        where.append(reason_condition(i.reason))
    if i.ticket_type:
        where.append(f"t.category = '{i.ticket_type}'")
    return where


def _aggregate(
    i: Intent,
    dim: str,
    expression: str,
    alias: str,
    source: str,
    where: list[str],
) -> str:
    count = alias.endswith(("数", "量", "人次")) and not alias.endswith("天数")
    metric = expression if count else f"ROUND({expression}, 2)"
    if i.series is not None:
        return i.series.query(
            owner="d" if i.metric in TRAFFIC else "u",
            period=dim,
            axis=i.dimension,
            measure=alias,
            expression=metric,
            source=source,
            where=where,
        )
    projection = f'{dim} AS "{i.dimension}", ' if dim else ""
    sql = f'SELECT {projection}{metric} AS "{alias}" FROM {source}'
    if where:
        sql += " WHERE " + " AND ".join(where)
    if dim:
        sql += f" GROUP BY {dim}"
        if i.dimension in TIME and i.limit == 200:
            sql += " ORDER BY 1"
        else:
            sql += " ORDER BY 2 " + ("ASC" if i.ascending else "DESC") + ", 1"
    if i.limit < 200:
        sql += f" LIMIT {i.limit}"
    return sql


def _customers(i: Intent, context: Context, dim: str, where: list[str], source: str) -> str:
    group = f"{dim} AS segment, " if dim else ""
    by = (dim + ", ") if dim else ""
    documented = i.metric in context.rules
    if i.metric == "retention":
        where.append("u.signup_date < '2025-12-01'")
        next_month = "DATE(u.signup_date, 'start of month', '+1 month')"
        until = "DATE(u.signup_date, 'start of month', '+2 months')"
        source = (
            "users u LEFT JOIN orders o ON o.user_id=u.user_id AND o.status='paid' "
            f"AND o.order_date >= {next_month} AND o.order_date < {until}"
        )
        return _aggregate(
            i,
            dim,
            "100.0 * COUNT(DISTINCT o.user_id) / NULLIF(COUNT(DISTINCT u.user_id),0)",
            "次月留存率",
            source,
            where,
        )
    if i.metric == "high_value" and dim and i.dimension not in {"区域", "渠道"}:
        raise Clarify("高价值客户按固定 90 天窗口统计，请改用区域或渠道拆分。")
    if i.metric == "repeat_rate" and documented:
        where.append(VALID)
    # Sum integer cents before comparing with an inclusive monetary boundary.
    # A floating sum can put exactly 2,000.00 just below the cutoff.
    measure = (
        "SUM(CAST(ROUND(o.paid_amount * 100) AS INTEGER)) AS spent_cents"
        if i.metric == "high_value"
        else "COUNT(*) AS purchases"
    )
    base = (
        f"SELECT {group}o.user_id AS customer, {measure} "
        f"FROM {source} WHERE {' AND '.join(where)} GROUP BY {by}o.user_id"
    )
    if i.metric == "high_value":
        if not documented:
            raise Clarify("缺少高价值客户的消费阈值，请补充业务口径。")
        cond = ["spent_cents >= 200000"]
        expr, label = "COUNT(*)", "高价值客户数"
    else:
        cond = []
        expr, label = "100.0 * AVG(CASE WHEN purchases>=2 THEN 1 ELSE 0 END)", "复购率"
    return f"WITH customer_totals AS ({base}) " + _aggregate(
        i, "segment" if dim else "", expr, label, "customer_totals", cond
    )


def _campaign(i: Intent, context: Context) -> str:
    if i.dimension not in ("活动", "渠道", "季度", "年份", "") or i.region:
        raise Clarify("活动费用按季度及渠道记录，不支持按月或地区分摊。")
    if i.start[5:] not in ("01-01", "04-01", "07-01", "10-01") or i.end[5:] not in (
        "03-31",
        "06-30",
        "09-30",
        "12-31",
    ):
        raise Clarify("活动费用请使用完整季度或年度，避免重复计算活动预算。")
    day = "c.start_date"
    dim = _dimension(i, day, "c")
    where = _filters(i, day, "c", False)
    if i.metric == "campaign_spend":
        return _aggregate(i, dim, "SUM(c.spend)", "活动支出", "campaigns c", where)
    source = "orders o JOIN users u ON o.user_id = u.user_id JOIN campaigns c ON c.campaign_id=o.campaign_id"
    where.append("o.status='paid'")
    if context.linked:
        where.append("u.is_test=0")
    expr = "SUM(o.paid_amount) / NULLIF(SUM(c.spend),0)"
    if i.metric not in context.rules:
        return _aggregate(i, dim, expr, "投入产出比", source, where)
    # Budgets must include campaigns with no paid orders. Aggregate at the
    # campaign grain first so neither a repeated nor a missing sale changes spend.
    payments = (
        "SELECT o.campaign_id, SUM(o.paid_amount) AS revenue "
        "FROM orders o JOIN users u ON u.user_id=o.user_id "
        "WHERE o.status='paid' AND u.is_test=0 GROUP BY o.campaign_id"
    )
    ledger = "campaigns c LEFT JOIN payments v ON v.campaign_id=c.campaign_id"
    return f"WITH payments AS ({payments}) " + _aggregate(
        i,
        dim,
        "SUM(COALESCE(v.revenue,0)) / NULLIF(SUM(c.spend), 0)",
        "投入产出比",
        ledger,
        _filters(i, day, "c", False),
    )


def compile_sql(i: Intent, context: Context) -> str:
    """Compile both current and historical values into the plan reviewed by the user."""
    if not i.comparison or i.attribution:
        return _single(i, context)
    _validate(i)
    special = {
        "repeat_rate": "复购率",
        "retention": "次月留存率",
        "high_value": "高价值客户数",
        "campaign_roi": "投入产出比",
        "campaign_spend": "活动支出",
    }
    label = special.get(i.metric) or EXPRESSIONS.get(i.metric, ("", ""))[1]
    if not label:
        raise Clarify("该指标不支持跨期比较。")
    return aligned_sql(i, label, lambda span: _single(span, context))


def _single(i: Intent, context: Context) -> str:
    """One grouping pass shared by live queries and the deterministic ablation harness."""
    _validate(i)
    m = i.metric
    missing = set(required_tables(i)).difference(context.tables)
    if missing:
        raise Clarify("当前检索上下文缺少关联表，请补充分析对象。")
    if m in CAMPAIGNS:
        return _campaign(i, context)
    if m in TRAFFIC:
        day, owner, source = "d.traffic_date", "d", "daily_traffic d"
    elif m in {"new_users", "retention"}:
        day, owner, source = "u.signup_date", "u", "users u"
    else:
        day, owner, source = "o.order_date", "u", "orders o JOIN users u ON u.user_id = o.user_id"
    if i.settlement:
        day = "r.refund_date"
    if i.ticket_date:
        day = "t.created_at"
    dim = _dimension(i, day, owner)
    where = _filters(i, day, owner, context.linked)
    if day in {"o.order_date", "r.refund_date", "t.created_at"} and m != "cancel_rate":
        where.append("o.status = 'paid'")
    if m in REFUNDS or i.cohort == "部分退款订单":
        source += " LEFT JOIN refunds r ON r.order_id = o.order_id"
        if i.refund_kind:
            where.append(
                "r.amount >= o.paid_amount"
                if i.refund_kind == "全额退款"
                else "r.amount < o.paid_amount"
            )
    if m in ITEMS:
        source += " JOIN order_items i ON i.order_id = o.order_id JOIN products p ON p.product_id = i.product_id"
    if m in TICKETS:
        source += (
            " LEFT JOIN" if m == "ticket_rate" else " JOIN"
        ) + " support_tickets t ON t.order_id = o.order_id"
    if i.dimension == "活动":
        source += " JOIN campaigns c ON o.campaign_id = c.campaign_id"
    if i.dimension == "原因":
        where.append("r.refund_id IS NOT NULL")
    if m in {"repeat_rate", "high_value", "retention"}:
        return _customers(i, context, dim, where, source)
    if m not in EXPRESSIONS:
        raise Clarify("该指标暂不支持本地统计，请更换指标或配置兼容模型。")
    if m in {"valid_gmv", "valid_aov", "valid_orders"} and m in context.rules:
        where.append(VALID)
    expr, label = EXPRESSIONS[m]
    if m == "shipping_delay" and m not in context.rules:
        raise Clarify("缺少延迟天数的业务阈值。")
    if m == "conversion" and m not in context.rules:
        expr = "100.0 * SUM(d.conversions) / NULLIF(SUM(d.visits),0)"
    return _aggregate(i, dim, expr, label, source, where)
