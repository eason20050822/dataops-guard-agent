"""Reconcile two order cohorts, then isolate segment, refund reason and fulfilment batch.

All amounts travel through integer cents. Refunds are booked against the purchase
date, even when settlement was in a later month. Each statement independently
applies the same scope and must pass through the standard read-only executor.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from backend.agent.calendar_pairs import Reference
from backend.agent.intent import EXPLAINABLE, Clarify, Intent
from backend.warehouse.generator import CHANNELS, END, REGIONS, START

_DAY = timedelta(days=1)


@dataclass(frozen=True)
class _Period:
    first: date
    last: date

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    @property
    def full_months(self) -> bool:
        return (
            self.first.day == 1 and self.last.day == monthrange(self.last.year, self.last.month)[1]
        )

    @property
    def label(self) -> str:
        start, stop = self.first, self.last
        if start == stop:
            return str(start)
        if self.full_months and start.year == stop.year:
            if start.month == stop.month:
                return start.strftime("%Y-%m")
            if start.month == 1 and stop.month == 12:
                return f"{start.year} 年"
            if (start.month - 1) % 3 == 0 and stop.month == start.month + 2:
                return f"{start.year} Q{stop.month // 3}"
            if (start.month, stop.month) in ((1, 6), (7, 12)):
                return f"{start.year} 年" + ("上半年" if start.month == 1 else "下半年")
        return f"{start} 至 {stop}"

    def predicate(self) -> str:
        return f"o.order_date BETWEEN '{self.first}' AND '{self.last}'"


def _periods(intent: Intent) -> tuple[_Period, _Period]:
    try:
        start, stop = date.fromisoformat(intent.start), date.fromisoformat(intent.end)
    except (ValueError, TypeError):
        raise Clarify("归因需要有效的起止日期。") from None
    if not START <= start <= stop <= END:
        raise Clarify(f"当前区间不在数仓快照内，请选择 {START} 至 {END} 之间的日期。")
    current = _Period(start, stop)
    if intent.reference is not None:
        ref = intent.reference
        if (
            type(ref) is not Reference
            or intent.equal_days
            or ref.comparison(start, stop) != intent.comparison
        ):
            raise Clarify("指定基期与比较方式不一致。")
        return _Period(ref.first, ref.last), current
    if intent.comparison == "同比":
        if start.year <= START.year:
            raise Clarify("同比需要完整的去年同期数据，请选择 2025 年内的区间。")
        previous_start = start.replace(year=start.year - 1)
        # The complete month of February includes leap day in a leap-year baseline.
        last_day = monthrange(stop.year - 1, stop.month)[1] if current.full_months else stop.day
        previous_end = date(stop.year - 1, stop.month, last_day)
    elif intent.equal_days:
        if type(intent.equal_days) is not int or intent.equal_days != current.days:
            raise Clarify("对照窗口天数必须与本期一致。")
        previous_start, previous_end = start - timedelta(days=current.days), start - _DAY
    elif current.full_months:
        months = (stop.year - start.year) * 12 + stop.month - start.month + 1
        year, month = divmod(start.year * 12 + start.month - 1 - months, 12)
        previous_start, previous_end = date(year, month + 1, 1), start - _DAY
    else:
        # Non-calendar rolling windows use the same number of inclusive days.
        previous_start, previous_end = start - (stop - start + _DAY), start - _DAY
    if previous_start < START or previous_end >= start:
        raise Clarify("缺少完整的对照期数据，请缩短查询区间或选择较晚的日期。")
    return _Period(previous_start, previous_end), current


def _scope(intent: Intent, *, population_comparison: bool = False) -> str:
    kinds = {"", "同比", "环比"}
    if intent.reference is not None:
        kinds |= {"较基期", "较上月同期"}
    if intent.metric not in EXPLAINABLE or intent.comparison not in kinds:
        raise Clarify("请选择支持归因的订单指标及同比或环比方式。")
    if any(
        (
            intent.category,
            intent.sku,
            intent.batch,
            intent.reason,
            intent.ticket_type,
            intent.ticket_date,
            intent.settlement,
            intent.refund_kind,
            intent.cohort,
            intent.exclusive,
            intent.day_class,
            intent.months,
            intent.series,
            intent.bound,
        )
    ):
        raise Clarify("归因支持按区域或渠道筛选，商品与批次请查看下钻结果。")
    clauses = [
        "o.status = 'paid'",
        "u.is_test IN (0, 1)" if population_comparison else "u.is_test = 0",
    ]
    for column, value, allowed in (
        ("region", intent.region, REGIONS),
        ("channel", intent.channel, CHANNELS),
    ):
        if value not in ("", *allowed):
            raise Clarify("请选择数仓内的区域和渠道。")
        if value:
            clauses.append(f"u.{column} = '{value}'")
    return " AND ".join(clauses)


def population_query(intent: Intent) -> str:
    """Compare two aggregate populations side by side. Never replace the official KPI."""
    amounts = {
        "net_gmv": "paid - returned",
        "paid_gmv": "paid",
        "refund_amount": "returned",
        "order_count": "1",
    }
    if (
        intent.metric not in amounts
        or intent.dimension not in {"", "区域", "渠道"}
        or intent.limit != 200
    ):
        raise Clarify("模拟对照仅支持净 GMV、实付、退款金额或支付订单数，可按区域或渠道分组。")
    scope = _scope(intent, population_comparison=True)
    if intent.comparison:
        prior, current = _periods(intent)
        dates = f"({prior.predicate()} OR {current.predicate()})"
    else:
        current = _Period(date.fromisoformat(intent.start), date.fromisoformat(intent.end))
        if not START <= current.first <= current.last <= END:
            raise Clarify("所选时间不在数仓快照内。")
        dates = current.predicate()
    group = {"渠道": "u.channel", "区域": "u.region", "": "'合计'"}[intent.dimension]
    value = amounts[intent.metric]
    divisors = "" if intent.metric == "order_count" else " / 100.0"
    measures = {
        "本期正式": "slot * (1 - is_test)",
        "本期含测试": "slot",
        "测试增量": "slot * is_test",
    }
    if intent.comparison:
        measures.update(
            {
                "基期正式": "(1 - slot) * (1 - is_test)",
                "基期含测试": "1 - slot",
                "正式变化": "(2 * slot - 1) * (1 - is_test)",
                "含测试变化": "2 * slot - 1",
            }
        )
    projection = ", ".join(
        f'SUM(({factor}) * ({value})){divisors} AS "{label}"' for label, factor in measures.items()
    )
    return f"""
        WITH ledger AS (
            SELECT {group} AS segment, u.is_test,
                   CASE WHEN {current.predicate()} THEN 1 ELSE 0 END AS slot,
                   CAST(ROUND(o.paid_amount * 100) AS INTEGER) AS paid,
                   CAST(ROUND(COALESCE(r.amount, 0) * 100) AS INTEGER) AS returned
            FROM orders o JOIN users u ON u.user_id = o.user_id
            LEFT JOIN refunds r ON r.order_id = o.order_id
            WHERE {scope} AND {dates}
        )
        SELECT segment AS "{intent.dimension or "范围"}", {projection}
        FROM ledger GROUP BY segment ORDER BY segment
    """.strip()


def _cohort(previous: _Period, current: _Period, scope: str) -> str:
    return f"""
        SELECT CASE WHEN o.order_date >= '{current.first}' THEN 1 ELSE 0 END AS slot,
               o.order_date, u.region, u.channel, o.delivery_days,
               CAST(ROUND(o.paid_amount * 100) AS INTEGER) AS paid,
               CAST(ROUND(COALESCE(r.amount, 0) * 100) AS INTEGER) AS returned
        FROM orders o
        JOIN users u ON u.user_id = o.user_id
        LEFT JOIN refunds r ON r.order_id = o.order_id
        WHERE {scope} AND ({previous.predicate()} OR {current.predicate()})
    """


# Shared projection keeps the monthly audit trail and period totals on one definition.
_MEASURES = """
               ROUND(COALESCE(SUM(c.paid), 0) / 100.0, 2) AS "实付GMV",
               ROUND(COALESCE(SUM(c.returned), 0) / 100.0, 2) AS "退款金额",
               ROUND(COALESCE(SUM(c.paid - c.returned), 0) / 100.0, 2) AS "净GMV",
               COUNT(c.paid) AS "支付订单数",
               ROUND(100.0 * AVG(c.returned > 0), 2) AS "退款率",
               ROUND(100.0 * AVG(c.delivery_days > 7), 2) AS "履约延迟率"
""".strip()


def _summary(previous: _Period, current: _Period, cohort: str) -> str:
    # Anchor on the unfiltered order calendar. A channel with no orders in one
    # period still gets a zero count there; its rates remain NULL, never 0%.
    return f"""
        WITH periods AS (
            SELECT DISTINCT CASE WHEN o.order_date >= '{current.first}' THEN 1 ELSE 0 END AS slot
            FROM orders o WHERE {previous.predicate()} OR {current.predicate()}
        ), cohort AS ({cohort})
        SELECT CASE WHEN p.slot = 0 THEN '{previous.label}' ELSE '{current.label}' END AS "周期",
               {_MEASURES},
               ROUND(AVG(c.delivery_days), 2) AS "平均配送天数"
        FROM periods p LEFT JOIN cohort c ON p.slot = c.slot
        GROUP BY p.slot ORDER BY p.slot
    """


def _contribution(
    intent: Intent, previous: _Period, current: _Period, cohort: str
) -> tuple[str, str]:
    if not intent.region and (intent.dimension != "渠道" or intent.channel):
        title, segment = "区域", "region"
    elif not intent.channel:
        title, segment = "渠道", "channel"
    else:
        # Align prior months to their current counterpart *before* grouping.
        # Otherwise a quarter-on-quarter breakdown produces six one-sided rows.
        title = "月份"
        if (
            (not current.full_months or intent.equal_days)
            and current.days <= 31
            and previous.days == current.days
        ):
            # A single month bucket would hide all day-by-day changes.
            title = "日期"
            shifted = f"DATE(order_date, '+{(current.first - previous.first).days} days')"
        elif current.full_months or intent.comparison == "同比":
            diff = (current.first.year - previous.first.year) * 12
            months = diff + current.first.month - previous.first.month
            shifted = f"DATE(order_date, 'start of month', '+{months} months')"
        else:
            days = (current.first - previous.first).days
            shifted = f"DATE(order_date, '+{days} days')"
        aligned = f"CASE WHEN slot = 0 THEN {shifted} ELSE order_date END"
        segment = f"SUBSTR({aligned}, 1, 7)" if title == "月份" else aligned
    order = "1" if title in {"月份", "日期"} else "4, 1"
    if intent.metric == "order_count":
        counts = f"""
            WITH cohort AS ({cohort})
            SELECT {segment} AS "{title}", SUM(1 - slot) AS "基期支付订单数",
                   SUM(slot) AS "本期支付订单数", SUM(2 * slot - 1) AS "订单数变化"
            FROM cohort GROUP BY 1 ORDER BY {order}
        """
        return f"{title}贡献", counts.strip()
    prior = "基期净GMV" if intent.comparison.startswith("较") else "上期净GMV"
    sql = f"""
        WITH cohort AS ({cohort})
        SELECT {segment} AS "{title}",
               ROUND(SUM((1 - slot) * (paid - returned)) / 100.0, 2) AS "{prior}",
               ROUND(SUM(slot * (paid - returned)) / 100.0, 2) AS "本期净GMV",
               ROUND(SUM((2 * slot - 1) * (paid - returned)) / 100.0, 2) AS "净额变化",
               ROUND(SUM((2 * slot - 1) * returned) / 100.0, 2) AS "新增退款额"
        FROM cohort GROUP BY 1 ORDER BY {order}
    """
    return f"{title}贡献", sql.strip()


def _reasons(scope: str) -> str:
    return f"""
        WITH by_reason AS (
            SELECT r.reason, COUNT(*) AS orders_count,
                   SUM(CAST(ROUND(r.amount * 100) AS INTEGER)) AS cents
            FROM orders o
            JOIN users u ON u.user_id = o.user_id
            JOIN refunds r ON r.order_id = o.order_id
            WHERE {scope} GROUP BY r.reason
        )
        SELECT reason AS "退款原因", orders_count AS "退款单数",
               ROUND(cents / 100.0, 2) AS "退款金额",
               ROUND(100.0 * cents / NULLIF(SUM(cents) OVER (), 0), 2) AS "退款额占比"
        FROM by_reason ORDER BY cents DESC, reason
    """


def _batches(scope: str) -> str:
    # Largest remainder allocation at order grain guarantees exact reconciliation
    # after rounding. Each order has at most one line per product, so line counts
    # are order counts *within* a SKU. They are not additive across SKUs.
    return f"""
        WITH lines AS (
            SELECT o.order_id, i.item_id, p.sku, i.batch_no, o.delivery_days,
                   CAST(ROUND(o.paid_amount * 100) AS INTEGER) AS paid,
                   CAST(ROUND(COALESCE(r.amount, 0) * 100) AS INTEGER) AS returned,
                   CAST(ROUND(i.unit_price * 100) AS INTEGER) * i.quantity AS subtotal
            FROM orders o
            JOIN users u ON u.user_id = o.user_id
            JOIN order_items i ON i.order_id = o.order_id
            JOIN products p ON p.product_id = i.product_id
            LEFT JOIN refunds r ON r.order_id = o.order_id
            WHERE {scope}
        ), shares AS (
            SELECT order_id, sku, batch_no, delivery_days, returned,
                   (returned * subtotal) / paid AS base_cents,
                   ROW_NUMBER() OVER (
                       PARTITION BY order_id ORDER BY (returned * subtotal) % paid DESC, item_id
                   ) AS priority
            FROM lines
        ), allocated AS (
            SELECT sku, batch_no, delivery_days, returned,
                   base_cents + CASE
                       WHEN priority <= returned - SUM(base_cents) OVER (PARTITION BY order_id)
                       THEN 1 ELSE 0 END AS cents
            FROM shares
        )
        SELECT sku AS "SKU", batch_no AS "批次", COUNT(*) AS "支付订单数",
               ROUND(SUM(cents) / 100.0, 2) AS "退款金额",
               ROUND(100.0 * SUM(cents) / NULLIF(SUM(SUM(cents)) OVER (), 0), 2) AS "退款额占比",
               ROUND(100.0 * AVG(returned > 0), 2) AS "退款率",
               ROUND(100.0 * AVG(delivery_days > 7), 2) AS "履约延迟率",
               ROUND(AVG(delivery_days), 2) AS "平均配送天数",
               SUM(returned > 0) AS "退款单数",
               SUM(delivery_days > 7) AS "延迟单数"
        FROM allocated GROUP BY sku, batch_no ORDER BY SUM(cents) DESC, sku, batch_no
    """


def attribution_queries(intent: Intent) -> list[tuple[str, str]]:
    """A comparison and contributions, with reason and batch detail for refund analysis."""
    scope = _scope(intent)
    previous, current = _periods(intent)
    cohort = _cohort(previous, current, scope)
    current_scope = f"{scope} AND {current.predicate()}"
    queries = [
        ("周期对比", _summary(previous, current, cohort).strip()),
        _contribution(intent, previous, current, cohort),
    ]
    if intent.metric != "order_count":
        queries.extend(
            [
                ("退款原因", _reasons(current_scope).strip()),
                ("批次与商品", _batches(current_scope).strip()),
            ]
        )
    return queries


def _month_label(previous: _Period, current: _Period) -> str:
    """Mark incomplete months by their covered days, including both sides of a boundary."""
    partial = []
    for window in (previous, current):
        first, last = window.first, window.last
        if first.day != 1:
            last_day = first.replace(day=monthrange(first.year, first.month)[1])
            partial.append(_Period(first, last_day))
        if last.day != monthrange(last.year, last.month)[1]:
            partial.append(_Period(last.replace(day=1), last))
    month = "SUBSTR(c.order_date, 1, 7)"
    if not partial:
        return month
    conditions = " ".join(
        f"WHEN c.order_date BETWEEN '{p.first}' AND '{p.last}' THEN '{p.label}'" for p in partial
    )
    return f"CASE {conditions} ELSE {month} END"


def trend_query(intent: Intent) -> tuple[str, str]:
    """Keep adjacent windows separate even when both fall in the same month."""
    scope = _scope(intent)
    previous, current = _periods(intent)
    cohort = _cohort(previous, current, scope)
    measures = 'COUNT(c.paid) AS "支付订单数"' if intent.metric == "order_count" else _MEASURES
    # Two rolling quarters fit the 200-row budget. The complete warehouse
    # calendar keeps dates with no paid orders in a selected channel visible.
    if (not current.full_months or intent.equal_days) and max(previous.days, current.days) <= 92:
        daily = f"""
            WITH calendar AS (
                SELECT DISTINCT o.order_date FROM orders o
                WHERE {previous.predicate()} OR {current.predicate()}
            ), cohort AS ({cohort})
            SELECT d.order_date AS "日期", {measures}
            FROM calendar d LEFT JOIN cohort c ON d.order_date = c.order_date
            GROUP BY d.order_date ORDER BY d.order_date
        """
        return "逐日拆解", daily.strip()
    month = _month_label(previous, current)
    sql = f"""
        WITH cohort AS ({cohort})
        SELECT {month} AS "月份", {measures}
        FROM cohort c GROUP BY 1 ORDER BY 1
    """
    return "逐月拆解", sql.strip()
