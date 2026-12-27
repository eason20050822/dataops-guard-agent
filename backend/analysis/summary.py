"""Summarize a single measure without summing percentages or inventing missing periods."""

import re
from calendar import monthrange
from datetime import date, timedelta

from backend.agent.intent import Intent
from backend.models import Analysis, Chart, Indicator, Row

from .measures import ADDITIVE, UNITS, change, display, indicator
from .sandbox import calculate, is_number, total

_TIME = {"日期", "月份", "季度"}
_GROUPS = {"区域", "渠道", "品类", "商品", "SKU", "批次", "原因", "工单类型", "活动"}
_ADVICE = {
    "退款率": "按退款原因和批次拆分，并同时核对各组支付单量。",
    "金额退款率": "同时查看退款单数和单笔退款金额，辨别金额占比的差异。",
    "净GMV": "分开核对实付和退款金额，判断净额变化来自哪一项。",
    "复购率": "把各组的有效购买人数和二次购买人数放在一起比较。",
    "转化率": "同时查看转化订单数和访客人次，检查分母变化。",
    "有效GMV": "单列全额退款单，与净 GMV 核对部分退款差额。",
    "高价值客户数": "按获客渠道比较近 90 天的达标人数与付费人数。",
    "次月留存率": "按注册月份核查下一自然月有支付的用户数。",
    "履约延迟率": "按配送批次核对超过 7 天的订单和对应退款记录。",
}


def fallback(rows: list[Row]) -> Analysis:
    if not rows:
        return Analysis(summary="当前范围没有记录。", actions=["核对日期和筛选条件后重试。"])
    return Analysis(
        summary=f"共返回 {len(rows)} 行。请在结果表中核对各列的统计口径。",
        caveat="缺少可比数值或明确的分组结构，未自动计算变化率。",
    )


def _prior(label: str, dimension: str, compare: str) -> str | None:
    """Match a calendar period, not the previous available row."""
    yearly = compare == "同比"
    try:
        if dimension == "日期":
            current = date.fromisoformat(label)
            prior = (
                current.replace(year=current.year - 1) if yearly else current - timedelta(days=1)
            )
            return str(prior)
        if dimension == "月份" and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", label):
            year, month = map(int, label.split("-"))
            if yearly:
                return f"{year - 1:04}-{month:02}"
            return f"{year - (month == 1):04}-{month - 1 or 12:02}"
        if dimension == "季度" and re.fullmatch(r"\d{4} Q[1-4]", label):
            year, q = map(int, label.split(" Q"))
            if yearly:
                return f"{year - 1:04} Q{q}"
            return f"{year - (q == 1):04} Q{q - 1 or 4}"
    except (ValueError, OverflowError):
        return None
    return None


def _partial_periods(i: Intent, group: str) -> set[str]:
    """Do not present a partial month's receipts as a full-period comparison."""
    if group == "日期":
        return set()
    start, end = date.fromisoformat(i.start), date.fromisoformat(i.end)
    quarter = group == "季度"

    def label(day: date) -> str:
        return f"{day.year} Q{(day.month - 1) // 3 + 1}" if quarter else str(day)[:7]

    partial = set()
    if start.day != 1 or (quarter and start.month % 3 != 1):
        partial.add(label(start))
    if end.day != monthrange(end.year, end.month)[1] or (quarter and end.month % 3 != 0):
        partial.add(label(end))
    return partial


def _extreme(row: Row, group: str, measure: str, name: str) -> Indicator:
    return Indicator(
        label=name,
        value=row[measure],
        unit=UNITS[measure],
        hint=str(row[group]),
    )


def _trend(i: Intent, rows: list[Row], group: str, metric: str) -> Analysis:
    unit, compare = UNITS[metric], i.comparison or "环比"
    periods = {r[group]: r[metric] for r in rows}
    latest = rows[-1]
    key, value = latest[group], latest[metric]
    prior = _prior(key, group, compare)
    partial = _partial_periods(i, group)
    incomplete = key in partial or prior in partial
    previous = None if incomplete else periods.get(prior)
    kpi = indicator(metric, value, previous, prior or "", compare)
    summary = f"{key} 的{metric}为 {display(value, unit)}{change(kpi, compare)}。"
    low, high = min(rows, key=lambda r: r[metric]), max(rows, key=lambda r: r[metric])
    if low[metric] != high[metric]:
        summary += f"返回区间内，{high[group]} 最高，为 {display(high[metric], unit)}。"
    caveat = ""
    if incomplete:
        caveat = "对比区间含不完整的月份或季度，未计算涨跌。"
    elif previous is None:
        caveat = f"结果中缺少{compare}的对应期间，未计算涨跌。"
    elif kpi.delta is None:
        caveat = "对照期数值不为正，未计算相对变化。"
    if not incomplete and partial.intersection(periods):
        caveat += "首尾有不完整期间，图中按实际覆盖天数汇总。"
    if len(rows) == 200:
        caveat += "当前仅显示前 200 期。"
    if metric == "次月留存率":
        caveat += "只统计有完整次月观察期的注册批次。"
    return Analysis(
        chart=Chart(type="line", x=group, series=[metric], unit=unit, title=f"{metric}趋势"),
        indicators=[
            kpi,
            _extreme(high, group, metric, "区间最高"),
            _extreme(low, group, metric, "区间最低"),
        ],
        summary=summary,
        actions=[_ADVICE.get(metric, f"按区域或渠道核对 {key} 的{metric}。")],
        caveat=caveat,
    )


def _grouped(i: Intent, rows: list[Row], group: str, metric: str) -> Analysis:
    unit = UNITS[metric]
    low, high = min(rows, key=lambda r: r[metric]), max(rows, key=lambda r: r[metric])
    aggregate = metric in ADDITIVE and i.limit == 200 and len(rows) < 200
    pie = aggregate and group not in _TIME and 2 <= len(rows) <= 6 and low[metric] > 0
    indicators = []
    count = len(rows)
    if count == 1:
        summary = f"{high[group]}的{metric}为 {display(high[metric], unit)}。"
        indicators.append(_extreme(high, group, metric, metric))
    elif high[metric] == low[metric]:
        summary = f"返回的 {count} 组{metric}均为 {display(high[metric], unit)}。"
        indicators.append(Indicator(label=metric, value=high[metric], unit=unit))
    else:
        summary = (
            f"返回的 {count} 组中，{high[group]}的{metric}最高，为 {display(high[metric], unit)}。"
            f"{low[group]}最低，为 {display(low[metric], unit)}。"
        )
        indicators.extend(
            [_extreme(high, group, metric, "最高值"), _extreme(low, group, metric, "最低值")]
        )
    if aggregate and count > 1:
        amount = total(row[metric] for row in rows)
        indicators.insert(0, Indicator(label=f"{metric}合计", value=amount, unit=unit))
        if pie and amount > 0 and high[metric] != low[metric]:
            portion = calculate("part * 100 / amount", part=high[metric], amount=amount)
            summary += f"{high[group]}占合计的 {display(portion, '%')}。"
    else:
        indicators.append(Indicator(label="返回分组", value=count, unit="组"))
    caveat = ""
    if i.limit < 200 or len(rows) == 200:
        caveat = "当前展示可能只涵盖部分分组，未推算总体。"
    elif unit == "%":
        caveat = "各组分母可能不同，不能用百分比的简单平均代表总体。"
    return Analysis(
        chart=Chart(
            type="pie" if pie else "bar",
            x=group,
            series=[metric],
            unit=unit,
            title=f"{metric} · 按{group}" + ("构成" if pie else "对比"),
        ),
        indicators=indicators,
        summary=summary,
        actions=[_ADVICE.get(metric, f"查看 {high[group]} 的明细，并核对其他{group}的规模。")],
        caveat=caveat,
    )


def summarize(i: Intent, rows: list[Row]) -> Analysis:
    columns = list(rows[0])
    if len(columns) not in (1, 2) or any(list(row) != columns for row in rows):
        return fallback(rows)
    metric = columns[-1]
    if metric not in UNITS or not all(is_number(r[metric]) for r in rows):
        return fallback(rows)
    if len(columns) == 1:
        if len(rows) != 1:
            return fallback(rows)
        value = rows[0][metric]
        unit = UNITS[metric]
        return Analysis(
            indicators=[Indicator(label=metric, value=value, unit=unit, hint=i.scope)],
            summary=f"{i.scope}，{metric}为 {display(value, unit)}。",
            actions=[_ADVICE.get(metric, "按月拆分同一指标，查看各期差异。")],
        )
    group = columns[0]
    if group not in _GROUPS | _TIME:
        return fallback(rows)
    labels = [r[group] for r in rows]
    if not all(isinstance(x, str) and 0 < len(x) <= 80 for x in labels) or len(set(labels)) != len(
        labels
    ):
        return fallback(rows)
    if group in _TIME and i.limit == 200 and len(rows) > 1:
        if labels != sorted(labels) or not all(_prior(x, group, "环比") for x in labels):
            return fallback(rows)
        return _trend(i, rows, group, metric)
    return _grouped(i, rows, group, metric)
