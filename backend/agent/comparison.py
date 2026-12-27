"""Align period aggregates by calendar position inside one approved SELECT.

A row offset (LAG) can pair unrelated periods when a month has no data. Here
a calendar slot has a unique integer key. A missing prior slot stays NULL.
"""

from calendar import monthrange
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

from backend.agent.intent import Clarify, Intent
from backend.warehouse.generator import END, START

_WIDTH = {"月份": 1, "季度": 3, "年份": 12}
_SLOT = {
    "月份": "CAST(SUBSTR(period_name,1,4) AS INTEGER)*12 + CAST(SUBSTR(period_name,6,2) AS INTEGER)-1",
    "季度": "CAST(SUBSTR(period_name,1,4) AS INTEGER)*4 + CAST(SUBSTR(period_name,7,1) AS INTEGER)-1",
    "年份": "CAST(period_name AS INTEGER)",
}


def _slot(day: date, width: int) -> int:
    return (day.year * 12 + day.month - 1) // width


def _first(slot: int, width: int) -> date:
    year, month = divmod(slot * width, 12)
    return date(year, month + 1, 1)


def aligned_sql(i: Intent, label: str, aggregate: Callable[[Intent], str]) -> str:
    """Read only the current and needed history span, expose only requested buckets."""
    dual = i.comparison == "同比和环比"
    if dual and i.dimension not in {"月份", "季度"}:
        raise Clarify("同比和环比并列查看时请按月或按季度分组。")
    if i.dimension not in _WIDTH or i.comparison not in {"同比", "环比", "同比和环比"}:
        raise Clarify("按月、季、年分组后可以做同比或环比。")
    if i.limit != 200:
        raise Clarify("时间对比需要保留完整期间，请移除排名限制后重试。")
    width = _WIDTH[i.dimension]
    first, last = date.fromisoformat(i.start), date.fromisoformat(i.end)
    start, end = _slot(first, width), _slot(last, width)
    if (
        first < START
        or last > END
        or last < first
        or first != _first(start, width)
        or last.month % width
        or last.day != monthrange(last.year, last.month)[1]
    ):
        raise Clarify("请选取完整自然月、季度或年份进行对比，避免把部分期间与整期比较。")
    shift = 12 // width if dual or i.comparison == "同比" else 1
    previous = max(START, _first(start - shift, width))
    source = aggregate(replace(i, comparison="", start=previous.isoformat()))
    # A retention cohort's last observed registration month can truncate a
    # quarter. Keep its level but suppress the comparison to a full period.
    guard = ""
    if i.metric == "retention":
        last_observed = END.replace(day=1) - timedelta(days=1)
        last_complete = _slot(last_observed, width) - int(bool(last_observed.month % width))
        guard = f" AND cur.slot <= {last_complete}"
    # Keep both reference paths independent. A missing year does not remove
    # a valid preceding month, and a row offset cannot skip missing periods.
    pairs = (
        [("同比", "ref", shift), ("环比", "prev", 1)] if dual else [(i.comparison, "ref", shift)]
    )
    projections = []
    joins = []
    for how, alias, lag in pairs:
        base = ("同期" if how == "同比" else "上期") + label
        ref_label = how + "基期" if dual else "基期"
        if label.endswith("率"):
            column = how + "变化(百分点)"
            delta = f"ROUND(cur.amount - {alias}.amount, 2)"
        else:
            column = how + "变化率"
            delta = f"CASE WHEN {alias}.amount > 0 THEN ROUND(100.0*(cur.amount-{alias}.amount)/{alias}.amount, 2) END"
        projections.append(
            f'{alias}.period_name AS "{ref_label}", {alias}.amount AS "{base}", {delta} AS "{column}"'
        )
        joins.append(f"LEFT JOIN indexed_periods {alias} ON {alias}.slot=cur.slot-{lag}{guard}")
    return f"""
        WITH grouped(period_name, amount) AS (
            {source}
        ), indexed_periods AS (
            SELECT period_name, amount, {_SLOT[i.dimension]} AS slot FROM grouped
        )
        SELECT cur.period_name AS "{i.dimension}", cur.amount AS "{label}",
               {", ".join(projections)}
        FROM indexed_periods cur
        {" ".join(joins)}
        WHERE cur.slot BETWEEN {start} AND {end}
        ORDER BY cur.slot
    """.strip()
