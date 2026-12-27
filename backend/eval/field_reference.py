"""Independent reference results for the 60 operational questions.

SQL only fetches source facts. Python selects cohorts, checks dates and computes the
aggregates. No imports from the agent, semantic layer or main evaluation pipeline.
Each number is the 1-based position in the frozen field_questions.json.
"""

from __future__ import annotations

import calendar
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import closing
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

Fact = dict[str, Any]
Facts = list[Fact]
Value = str | int | float | None
Rows = list[list[Value]]
References = dict[int, Rows]
Window = tuple[str, str]
Aggregate = Callable[[Facts], int | float]

_YEAR = ("2025-01-01", "2025-12-31")
_Q4 = ("2025-10-01", "2025-12-31")
_NOV = ("2025-11-01", "2025-11-30")
_DEC = ("2025-12-01", "2025-12-31")


def _round(numerator: int | Decimal, denominator: int | Decimal = 1) -> float:
    if not denominator:
        raise ValueError("对账样本缺少有效分母，请检查独立数仓。")
    return float(
        (Decimal(numerator) / Decimal(denominator)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    )


def _cents(value: float | None) -> int:
    amount = Decimal(str(0 if value is None else value)) * 100
    if not amount.is_finite() or amount != int(amount):
        raise ValueError("对账金额必须精确到分。")
    return int(amount)


def _read_facts(path: Path) -> tuple[Facts, Facts]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        # Time and region filters are applied independently of the production SQL.
        # Sorting before filtering preserves a buyer's first order across years.
        orders = [
            dict(row)
            for row in db.execute("""
            SELECT o.order_id AS oid, o.order_date AS day, o.user_id AS uid,
                   o.paid_amount, o.delivery_days, u.region, u.channel,
                   u.signup_date AS signup, r.refund_date AS settled, r.reason,
                   r.amount AS refund_amount, t.created_at AS created,
                   t.category AS topic, t.resolution_hours, t.satisfaction
            FROM orders o JOIN users u ON o.user_id=u.user_id
            LEFT JOIN refunds r ON r.order_id=o.order_id
            LEFT JOIN support_tickets t ON t.order_id=o.order_id
            WHERE o.status='paid' AND u.is_test=0
            ORDER BY o.order_date, o.order_id
        """)
        ]
        if len({row["oid"] for row in orders}) != len(orders):
            raise ValueError("订单与售后记录关联后产生重复订单。")

        # A join to the item table at order grain would count some orders twice.
        lines = defaultdict(list)
        for row in db.execute("""
            SELECT i.order_id, i.unit_price, i.quantity, p.sku, p.product_name, p.category
            FROM order_items i JOIN products p ON p.product_id=i.product_id
            ORDER BY i.order_id, i.item_id
        """):
            amount = _cents(row["unit_price"]) * row["quantity"]
            lines[row["order_id"]].append(
                (row["sku"], row["product_name"], row["category"], amount)
            )
        for order in orders:
            order["paid"] = _cents(order["paid_amount"])
            order["refund"] = _cents(order["refund_amount"])
            order["net"] = order["paid"] - order["refund"]
            order["lines"] = lines[order["oid"]]
            order["skus"] = {sku for sku, _, _, _ in order["lines"]}
            order["categories"] = {category for _, _, category, _ in order["lines"]}
            if order["paid"] != sum(value for *_, value in order["lines"]):
                raise ValueError("订单金额和商品行小计未对齐。")

        visits = [
            dict(row)
            for row in db.execute("""
            SELECT traffic_date AS day, region, channel, visitors, conversions FROM daily_traffic
        """)
        ]
    return orders, visits


def _select(
    rows: Facts, window: Window, region: str | None = None, *, by: str = "day", **criteria: str
) -> Facts:
    start, stop = window
    return [
        row
        for row in rows
        if row[by]
        and start <= row[by] <= stop
        and (region is None or row["region"] == region)
        and all(row[key] == value for key, value in criteria.items())
    ]


def _group(rows: Facts, field: str, aggregate: Aggregate = len) -> Rows:
    buckets = defaultdict(list)
    for row in rows:
        buckets[row[field]].append(row)
    return [[key, aggregate(members)] for key, members in sorted(buckets.items())]


def _gross(rows: Facts) -> float:
    return _round(sum(row["paid"] for row in rows), 100)


def _net(rows: Facts) -> float:
    return _round(sum(row["net"] for row in rows), 100)


def _refunds(rows: Facts) -> float:
    return _round(sum(row["refund"] for row in rows), 100)


def _average(rows: Facts, key: str) -> float:
    return _round(sum(Decimal(str(row[key])) for row in rows), len(rows))


def _aov(rows: Facts) -> float:
    return _round(sum(row["paid"] for row in rows), 100 * len(rows))


def _conversion(rows: Facts) -> float:
    return _round(
        100 * sum(row["conversions"] for row in rows), sum(row["visitors"] for row in rows)
    )


def _refund_ratio(rows: Facts) -> float:
    return _round(100 * sum(row["refund"] for row in rows), sum(row["paid"] for row in rows))


def _valid_counts(rows: Facts) -> Counter:
    return Counter(row["uid"] for row in rows if row["net"] > 0)


def _repeat_rate(rows: Facts) -> float:
    customers = _valid_counts(rows)
    return _round(100 * sum(count >= 2 for count in customers.values()), len(customers))


def _change(now: float, before: float, *, points: bool = False) -> float:
    # Rates are compared in points. Both inputs are the visible, rounded values.
    base = Decimal(str(before))
    delta = Decimal(str(now)) - base
    return _round(delta) if points else _round(delta * 100, base)


def _pair(before: float, now: float) -> Rows:
    return [[before, now, _change(now, before)]]


def _period(year: int, index: int, quarter: bool = False) -> Window:
    first, last = (3 * index - 2, 3 * index) if quarter else (index, index)
    return (
        date(year, first, 1).isoformat(),
        date(year, last, calendar.monthrange(year, last)[1]).isoformat(),
    )


def _time_cases(orders: Facts) -> References:
    def east(start: str, stop: str) -> Facts:
        return _select(orders, (start, stop), "华东")

    march_to_may = _select(orders, ("2025-03-01", "2025-05-31"), "华北")
    buyers = defaultdict(set)
    for order in march_to_may:
        buyers[order["day"][:7]].add(order["uid"])
    weekends = [
        o for o in _select(orders, _YEAR, "华东") if date.fromisoformat(o["day"]).weekday() >= 5
    ]
    workdays = [
        o for o in _select(orders, _DEC, "华南") if date.fromisoformat(o["day"]).weekday() < 5
    ]
    return {
        1: [[_net(east("2025-12-05", "2025-12-11"))]],
        2: [[_net(east("2025-12-01", "2025-12-10"))]],
        3: [[_net(east("2025-12-11", "2025-12-20"))]],
        4: [[len(_select(orders, ("2025-11-24", "2025-11-30"), "华北"))]],
        5: [[_gross(east("2025-11-11", "2025-11-11"))]],
        6: [[_aov(weekends)]],
        7: _group(workdays, "day"),
        8: _group(east("2025-11-01", "2025-11-15"), "day", _net),
        9: [[month, len(ids)] for month, ids in sorted(buyers.items())],
        10: [[_gross(east("2025-07-01", "2025-08-31"))]],
        11: [[_gross(_select(orders, ("2025-12-31", "2025-12-31"), "华东", channel="广告"))]],
        12: _pair(
            _net(_select(orders, ("2025-11-07", "2025-11-13"), "华北")),
            _net(_select(orders, ("2025-11-14", "2025-11-20"), "华北")),
        ),
    }


def _return_cases(orders: Facts) -> References:
    returned = [o for o in orders if o["refund"]]
    q4 = _select(returned, _Q4, "华东")
    north = _select(orders, _DEC, "华北")
    quality = _select(returned, _NOV, "华东", reason="质量问题")
    settled = _select(returned, _NOV, "华东", by="settled")
    return {
        13: _group(quality, "day"),
        14: _group([r for r in settled if r["reason"] == "质量问题"], "settled", _refunds),
        15: _group(settled, "reason"),
        16: _group(_select(returned, _NOV, "华南", by="settled"), "settled"),
        17: [[sum(o["reason"] == "履约延迟" and o["net"] > 0 for o in q4)]],
        18: [[sum(o["reason"] == "无理由" and o["net"] == 0 for o in q4)]],
        19: [[_gross([o for o in north if o["net"] > 0])]],
        20: [[_refunds([o for o in q4 if o["reason"] == "质量问题"])]],
        21: [[_refunds([o for o in q4 if o["reason"] == "履约延迟"])]],
        22: [[sum(o["refund"] > 30_000 for o in _select(returned, _YEAR, "华东"))]],
        23: [[sum(o["reason"] in {"质量问题", "规格不符"} for o in q4)]],
        24: [[_refunds(_select(returned, _Q4, "华东", by="settled", reason="履约延迟"))]],
    }


def _service_cases(orders: Facts) -> References:
    tickets = [o for o in orders if o["created"]]
    nov = _select(tickets, _NOV, by="created")
    dec = _select(tickets, _DEC, by="created")
    logistics = _select(tickets, _DEC, "华东", topic="物流催单")
    west = _select(tickets, _Q4, "西部", by="created")
    first_days = _select(tickets, ("2025-11-01", "2025-11-10"), by="created", topic="售后退款")
    return {
        25: _group(_select(tickets, _NOV, "华东", by="created", topic="物流催单"), "created"),
        26: _group(_select(tickets, _NOV, "华东", by="created", topic="售后退款"), "created"),
        27: _group(dec, "created"),
        28: _group(dec, "topic"),
        29: [[_average([o for o in dec if o["topic"] == "支付问题"], "resolution_hours")]],
        30: [[sum(o["satisfaction"] < 3 for o in logistics)]],
        31: [[sum(o["resolution_hours"] > 24 for o in nov)]],
        32: _group(_select(tickets, _NOV, "华南"), "topic"),
        33: _group(_select(tickets, _DEC), "day"),
        34: _group(west, "channel", lambda rows: _average(rows, "satisfaction")),
        35: [[sum(o["region"] == "华东" and o["topic"] == "商品咨询" for o in dec)]],
        36: [[len(first_days)]],
    }


def _product_and_customer_cases(orders: Facts, visits: Facts) -> References:
    q4 = _select(orders, _Q4, "华东")
    sku_orders = [o for o in q4 if "AX-17" in o["skus"]]
    sales = Counter()
    for order in q4:
        for _, name, category, subtotal in order["lines"]:
            if category == "数码":
                sales[name] += subtotal
    beauty = [o for o in q4 if "美妆" in o["categories"]]
    tech_buyers = {o["uid"] for o in _select(orders, _DEC) if "数码" in o["categories"]}
    ads = _select(orders, _DEC, channel="广告")
    new = [o for o in _select(orders, _DEC, "华东") if _DEC[0] <= o["signup"] <= _DEC[1]]
    year = _select(orders, _YEAR, "华东")
    counts = _valid_counts(year)
    first_paid = {}
    for order in orders:
        first_paid.setdefault(order["uid"], order)

    return {
        37: [[sum(len(o["skus"]) == 1 for o in sku_orders)]],
        38: [[_gross(sku_orders)]],
        39: [[_average(sku_orders, "delivery_days")]],
        40: [[name, _round(amount, 100)] for name, amount in sales.most_common(3)],
        41: [[_round(100 * sum(o["refund"] > 0 for o in beauty), len(beauty))]],
        42: [[len(tech_buyers)]],
        43: [[sum(o["paid"] > 50_000 for o in q4)]],
        44: [[_gross([o for o in ads if o["net"] > 0])]],
        45: [[_gross(new)]],
        46: [[_net([o for o in year if counts[o["uid"]] >= 2])]],
        47: [[_aov(_select(list(first_paid.values()), _YEAR, "华东"))]],
        48: [[_conversion(_select(visits, _DEC, "华东", channel="自然"))]],
    }


def _comparison_cases(orders: Facts, visits: Facts) -> References:
    east = _select(orders, _YEAR, "华东")
    south = _select(orders, _YEAR, "华南")

    def comparisons(
        source: Facts,
        metric: Aggregate,
        periods: range,
        *,
        quarter: bool,
        yoy: bool,
        points: bool = False,
    ) -> Rows:
        def label(year: int, index: int) -> str:
            return f"{year} Q{index}" if quarter else f"{year}-{index:02d}"

        result = []
        count = 4 if quarter else 12
        for index in periods:
            ref_year = 2024 if yoy or index == 1 else 2025
            ref_index = index if yoy else (index - 2) % count + 1
            now = metric(_select(source, _period(2025, index, quarter), "华东"))
            before = metric(_select(source, _period(ref_year, ref_index, quarter), "华东"))
            result.append(
                [
                    label(2025, index),
                    now,
                    label(ref_year, ref_index),
                    before,
                    _change(now, before, points=points),
                ]
            )
        return result

    october = _period(2025, 10)
    base_south = _net(_select(orders, _period(2024, 11), "华南"))
    now_south = _net(_select(south, _NOV))
    prev_south = _net(_select(south, october))
    months = []
    for region, source in (("华东", east), ("华南", south)):
        for month in range(1, 13):
            period = _select(source, _period(2025, month))
            if period:
                rate = _round(100 * sum(o["refund"] > 0 for o in period), len(period))
                months.append([region, month, rate])

    return {
        49: _pair(len(_select(east, october)), len(_select(east, _NOV))),
        50: _pair(_net(_select(east, october)), _net(_select(east, _DEC))),
        51: _pair(_net(_select(east, _period(2025, 2, True))), _net(_select(east, _Q4))),
        52: [
            [
                base_south,
                now_south,
                _change(now_south, base_south),
                prev_south,
                _change(now_south, prev_south),
            ]
        ],
        53: comparisons(orders, _refunds, range(1, 5), quarter=True, yoy=True),
        54: comparisons(orders, _aov, range(10, 13), quarter=False, yoy=False),
        55: comparisons(orders, _repeat_rate, range(1, 5), quarter=True, yoy=True, points=True),
        56: [[m, _net(_select(east, _period(2025, m)))] for m in (11, 12)],
        57: months,
        58: comparisons(visits, _conversion, range(1, 5), quarter=True, yoy=False, points=True),
        59: comparisons(orders, _refund_ratio, range(1, 4), quarter=False, yoy=True, points=True),
        60: _pair(
            _net(_select(east, ("2025-10-15", "2025-10-30"))),
            _net(_select(east, ("2025-11-15", "2025-11-30"))),
        ),
    }


def reference_results(path: Path) -> References:
    """Rebuild all control rows using only the read-only synthetic facts."""
    orders, visits = _read_facts(path)
    references = {
        **_time_cases(orders),
        **_return_cases(orders),
        **_service_cases(orders),
        **_product_and_customer_cases(orders, visits),
        **_comparison_cases(orders, visits),
    }
    if set(references) != set(range(1, 61)):
        raise ValueError("独立对账未覆盖全部经营问数。")
    return references
