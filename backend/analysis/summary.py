"""Summarize a single measure without summing percentages or inventing missing periods."""

import re
from calendar import monthrange
from datetime import date, timedelta

from backend.agent.intent import Intent
from backend.agent.planner import EXPRESSIONS, REFUNDS
from backend.models import Analysis, Chart, Indicator, Row
from backend.warehouse.generator import END

from .measures import ADDITIVE, UNITS, change, display, indicator
from .sandbox import calculate, is_number, total

_TIME = {"日期", "月份", "季度", "年份"}
# A signup cohort needs *all* of the next calendar month. The synthetic
# snapshot ends on the last day of a month. See planner._customers.
LAST_COHORT = END.replace(day=1) - timedelta(days=1)
# Bounds from generator._service and populate. Late parcels generate refunds
# within 7 days, other parcels within 5 delivery days + 4 processing days.
_REFUND_LAG = timedelta(days=max(7, 5 + 4))
_DELIVERY_LAG = timedelta(days=15)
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
        if dimension == "年份" and re.fullmatch(r"[1-9][0-9]{3}", label):
            return f"{int(label) - 1:04}"
        if dimension == "日期" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", label):
            current = date.fromisoformat(label)
            prior = (
                current.replace(year=current.year - 1) if yearly else current - timedelta(days=1)
            )
            return str(prior)
        if dimension == "月份" and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", label):
            year, month = map(int, label.split("-"))
            if yearly:
                return f"{year - 1:04}-{month:02}"
            return f"{year - (month == 1):04}-{month - 1 or 12:02}"
        if dimension == "季度" and re.fullmatch(r"[0-9]{4} Q[1-4]", label):
            year, q = map(int, label.split(" Q"))
            if yearly:
                return f"{year - 1:04} Q{q}"
            return f"{year - (q == 1):04} Q{q - 1 or 4}"
    except (ValueError, OverflowError):
        return None
    return None


def _partial_periods(i: Intent, group: str) -> set[str]:
    """Compare coverage of actual cohorts, not just the requested dates."""
    if group == "日期":
        return set()
    start, end = date.fromisoformat(i.start), date.fromisoformat(i.end)
    if i.metric == "retention":
        end = min(end, LAST_COHORT)
    months = {"月份": 1, "季度": 3, "年份": 12}[group]

    def label(day: date) -> str:
        if group == "年份":
            return str(day.year)
        if group == "季度":
            return f"{day.year} Q{(day.month - 1) // 3 + 1}"
        return str(day)[:7]

    partial = set()
    if start.day != 1 or (start.month - 1) % months:
        partial.add(label(start))
    if end.day != monthrange(end.year, end.month)[1] or end.month % months:
        partial.add(label(end))
    return partial


def _observation(i: Intent, result: Analysis) -> Analysis:
    """Surface censoring in the visible summary as well as the detail view."""
    end = date.fromisoformat(i.end)
    if i.months:
        month = i.months.chosen(i.start, i.end)[-1]
        end = date(end.year, month, monthrange(end.year, month)[1])
    if i.metric == "retention":
        if end > LAST_COHORT:
            result.summary += f"注册批次截至 {LAST_COHORT}。"
        result.caveat += "只统计有完整次月观察期的注册批次。"
    elif (
        (i.metric in REFUNDS or i.cohort == "部分退款订单")
        and not i.settlement
        and end > END - _REFUND_LAG
    ):
        result.summary += f"退款仅计至 {END}。"
        result.caveat += "按下单日归集已结算退款，末期订单仍可能发生退款。"
    elif i.metric in {"shipping_delay", "avg_delivery"} and end > END - _DELIVERY_LAG:
        result.caveat += f"配送天数为模拟的最终用时，末期订单可能在 {END} 后送达。"
    return result


def _extreme(row: Row, group: str, measure: str, name: str) -> Indicator:
    return Indicator(
        label=name,
        value=row[measure],
        unit=UNITS[measure],
        hint=str(row[group]),
    )


def _trend(i: Intent, rows: list[Row], group: str, metric: str, base_column: str = "") -> Analysis:
    unit = UNITS[metric]
    compare = i.comparison or ("同比" if group == "年份" else "环比")
    periods = {r[group]: r[metric] for r in rows}
    latest = rows[-1]
    key, value = latest[group], latest[metric]
    prior = _prior(key, group, compare)
    partial = _partial_periods(i, group)
    incomplete = key in partial or prior in partial
    previous = None if incomplete else (latest[base_column] if base_column else periods.get(prior))
    kpi = indicator(metric, value, previous, prior or "", compare)
    caption = key
    if key in partial:
        caption = f"{key}（部分时段）"
        kpi.hint = f"{key} 覆盖不完整"
    summary = f"{caption} 的{metric}为 {display(value, unit)}{change(kpi, compare)}。"
    complete = [r for r in rows if r[group] not in partial]
    indicators = [kpi]
    if key not in partial and len(complete) >= 2:
        low, high = min(complete, key=lambda r: r[metric]), max(complete, key=lambda r: r[metric])
        if low[metric] != high[metric]:
            scope = "完整期" if len(complete) < len(rows) else "区间"
            summary += f"{scope}内，{high[group]} 最高，为 {display(high[metric], unit)}。"
            indicators.extend(
                [
                    _extreme(high, group, metric, scope + "最高"),
                    _extreme(low, group, metric, scope + "最低"),
                ]
            )
    caveat = ""
    if incomplete:
        caveat = f"对比区间含不完整的{group}，未计算涨跌。"
    elif previous is None:
        caveat = f"结果中缺少{compare}的对应期间，未计算涨跌。"
    elif kpi.delta is None:
        caveat = "对照期数值不为正，未计算相对变化。"
    if not incomplete and partial.intersection(periods):
        caveat += "首尾有不完整期间，图中按实际覆盖天数汇总。"
    if len(rows) == 200:
        caveat += "当前仅显示前 200 期。"
    series = [metric]
    title = f"{metric}趋势"
    if base_column:
        present = sum(is_number(r[base_column]) for r in rows)
        if present:
            series.append(base_column)
            title = f"{metric} · {compare}对照"
            if present < len(rows):
                caveat += f"有 {len(rows) - present} 期缺少可比基期，相关列留空。"
        elif not caveat:
            caveat = "选定时段没有可比基期。"
        caveat += "变化按表内数值计算，比例指标按百分点相减。"
    return Analysis(
        chart=Chart(
            type="line" if len(rows) > 1 else "bar", x=group, series=series, unit=unit, title=title
        ),
        indicators=indicators,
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
    ranked_time = group in _TIME and i.limit < 200
    partial = _partial_periods(i, group) if group in _TIME else set()
    focus = high
    if ranked_time:
        focus, direction = (low, "最低") if i.ascending else (high, "最高")
        summary = f"{focus[group]} 的{metric}{direction}，为 {display(focus[metric], unit)}。"
        indicators.append(_extreme(focus, group, metric, metric + direction))
    elif count == 1:
        qualifier = "（部分时段）" if high[group] in partial else ""
        summary = f"{high[group]}{qualifier}的{metric}为 {display(high[metric], unit)}。"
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
    elif unit == "%" and count > 1:
        caveat = "各组分母可能不同，不能用百分比的简单平均代表总体。"
    if ranked_time and partial:
        caveat += f"排名含不完整的{group}，采用实际覆盖范围。"
    elif high[group] in partial:
        caveat += f"当前{group}覆盖不完整，仅统计查询范围内的可观测记录。"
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
        actions=[_ADVICE.get(metric, f"查看 {focus[group]} 的明细，并核对其他{group}的规模。")],
        caveat=caveat,
    )


def _valid_alignment(i: Intent, rows: list[Row], columns: list[str], how: str) -> bool:
    """Check SQL period pairs and recompute every displayed change in the numeric sandbox."""
    group, metric, period, base, change_column = columns
    if (
        group not in {"月份", "季度", "年份"}
        or group != i.dimension
        or metric not in UNITS
        or how not in {"同比", "环比"}
        or period != (how + "基期" if i.comparison == "同比和环比" else "基期")
    ):
        return False
    expected_base = ("同期" if how == "同比" else "上期") + metric
    expected_change = how + ("变化(百分点)" if UNITS[metric] == "%" else "变化率")
    if base != expected_base or change_column != expected_change:
        return False
    last = ""
    partial = _partial_periods(i, group)
    for row in rows:
        current = row[group]
        if not isinstance(current, str) or current <= last or not is_number(row[metric]):
            return False
        last = current
        target = _prior(current, group, how)
        if not target:
            return False
        if row[period] is None:
            if row[base] is not None or row[change_column] is not None:
                return False
            continue
        if row[period] != target or current in partial or not is_number(row[base]):
            return False
        check = indicator(metric, row[metric], row[base], target, how)
        reported = row[change_column]
        if check.delta is None:
            if reported is not None:
                return False
        elif not is_number(reported) or abs(reported - check.delta) > 0.011:
            return False
    return True


def _aligned_trend(i: Intent, rows: list[Row], columns: list[str]) -> Analysis:
    if not _valid_alignment(i, rows, columns, i.comparison):
        return fallback(rows)
    group, metric, _, base, _ = columns
    return _observation(i, _trend(i, rows, group, metric, base))


def _dual_trend(i: Intent, rows: list[Row], columns: list[str]) -> Analysis:
    """Two separate calendar joins. Recheck both dates, measures and deltas."""
    if (
        len(columns) != 8
        or i.dimension not in {"月份", "季度"}
        or any(list(row) != columns for row in rows)
        or not _valid_alignment(i, rows, columns[:5], "同比")
        or not _valid_alignment(i, rows, columns[:2] + columns[5:], "环比")
    ):
        return fallback(rows)
    group, metric = columns[:2]
    if i.metric in EXPRESSIONS and EXPRESSIONS[i.metric][1] != metric:
        return fallback(rows)
    latest = rows[-1]
    unit = UNITS[metric]
    when = latest[group]
    if when in _partial_periods(i, group):
        when += "（部分时段）"
    value = latest[metric]
    cards = [Indicator(label=metric, value=value, unit=unit, hint=when)]
    summary = f"{when} 的{metric}为 {display(value, unit)}。"
    series = [metric]
    for how, prefix in (("同比", "同期"), ("环比", "上期")):
        label = prefix + metric
        prior = latest[how + "基期"]
        base = latest[label]
        if any(is_number(row[label]) for row in rows):
            series.append(label)
        kpi = indicator(metric, value, base, prior or "", how)
        hint = f"{prior} · {display(base, unit)}" if is_number(base) else "缺少完整基期"
        cards.append(Indicator(label=how + "变化", value=kpi.delta, unit=kpi.delta_unit, hint=hint))
        if kpi.delta is None:
            summary += f"{how}缺少完整或有效的基数。"
        else:
            summary += f"{prior} 为 {display(base, unit)}{change(kpi, how)}。"
    return _observation(
        i,
        Analysis(
            chart=Chart(
                type="line" if len(rows) > 1 else "bar",
                x=group,
                series=series,
                unit=unit,
                title=f"{metric} · 同比与环比",
            ),
            summary=summary,
            indicators=cards,
            caveat="同比对照上年同一自然期，环比对照紧邻的上一自然期，缺失的参考值保留为空。"
            + ("比例变化按百分点计算。" if unit == "%" else "增幅使用正的基期值作分母。"),
            actions=[_ADVICE.get(metric, "先检查同一时期的季节性，再检查相邻期间的变化。")],
        ),
    )


def _parallel(i: Intent, rows: list[Row]) -> Analysis:
    """Check calendar keys and measure columns before comparing member values."""
    axis = i.dimension
    if not i.series or axis not in _TIME or i.metric not in EXPRESSIONS:
        return fallback(rows)
    metric = EXPRESSIONS[i.metric][1]
    names = i.series.labels(metric)
    if any(list(row) != [axis, *names] for row in rows) or any(
        row[k] is not None and not is_number(row[k]) for row in rows for k in names
    ):
        return fallback(rows)
    dates = [row[axis] for row in rows]
    if not all(isinstance(t, str) and _prior(t, axis, "环比") for t in dates) or dates != sorted(
        set(dates)
    ):
        return fallback(rows)
    unit = UNITS[metric]
    partial = _partial_periods(i, axis)
    now = rows[-1]
    key = dates[-1]
    how = "同比" if axis == "年份" else "环比"
    earlier = _prior(key, axis, how)
    prior = next((r for r in rows if r[axis] == earlier), {})
    if key in partial or earlier in partial:
        prior = {}
    cards = []
    values = []
    for member, name in zip(i.series.members, names, strict=True):
        value = now[name]
        card = indicator(metric, value, prior.get(name), earlier or "", how)
        card.label = name
        if not card.hint:
            card.hint = key + (" · 部分时段" if key in partial else "")
        cards.append(card)
        values.append(member + (" " + display(value, unit) if is_number(value) else " 暂无记录"))
    label = key + ("（部分时段）" if key in partial else "")
    summary = f"{label} 的{metric}，" + "，".join(values) + "。"
    if len(names) == 2:
        a, b = names
        gap_unit = "个百分点" if unit == "%" else unit
        gaps = {
            row[axis]: abs(calculate("a-b", a=row[a], b=row[b]))
            for row in rows
            if is_number(row[a]) and is_number(row[b]) and row[axis] not in partial
        }
        if key in gaps:
            summary += f"两组相差 {display(gaps[key], gap_unit)}。"
            cards.append(
                Indicator(label="本期差距", value=gaps[key], unit=gap_unit, hint=key + " · 绝对值")
            )
        if len(gaps) > 1:
            peak = max(gaps.values())
            periods = [t for t in gaps if gaps[t] == peak]
            hint = periods[0] if len(periods) == 1 else f"{len(periods)} 个时段并列"
            cards.append(Indicator(label="最大差距", value=peak, unit=gap_unit, hint=hint))
            if len(periods) == 1 and periods[0] != key:
                summary += f"完整时段中，{hint} 差距最大，达到 {display(peak, gap_unit)}。"
    result = Analysis(
        chart=Chart(
            type="line" if len(rows) > 1 else "bar",
            x=axis,
            series=names,
            unit=unit,
            title=f"{metric} · {i.series.axis}对照",
        ),
        indicators=cards,
        summary=summary,
        actions=[_ADVICE.get(metric, "检查同一时段各组的订单或访问量，并核对分组样本量。")],
        caveat="先按时间和"
        + i.series.axis
        + "分别计算，缺少记录的分组保留为空。"
        + ("比例差距按百分点计算，各组使用自己的分母。" if unit == "%" else ""),
    )
    return _observation(i, result)


def summarize(i: Intent, rows: list[Row]) -> Analysis:
    if i.series:
        return _parallel(i, rows)
    columns = list(rows[0])
    if i.comparison == "同比和环比":
        return _dual_trend(i, rows, columns)
    if len(columns) not in (1, 2, 5) or any(list(row) != columns for row in rows):
        return fallback(rows)
    if len(columns) == 5:
        return _aligned_trend(i, rows, columns)
    metric = columns[-1]
    if metric not in UNITS or not all(is_number(r[metric]) for r in rows):
        return fallback(rows)
    if len(columns) == 1:
        if len(rows) != 1:
            return fallback(rows)
        value = rows[0][metric]
        unit = UNITS[metric]
        result = Analysis(
            indicators=[Indicator(label=metric, value=value, unit=unit, hint=i.scope)],
            summary=f"{i.scope}，{metric}为 {display(value, unit)}。",
            actions=[_ADVICE.get(metric, "按月拆分同一指标，查看各期差异。")],
        )
        return _observation(i, result)
    group = columns[0]
    if group not in _GROUPS | _TIME:
        return fallback(rows)
    labels = [r[group] for r in rows]
    if not all(isinstance(x, str) and 0 < len(x) <= 80 for x in labels) or len(set(labels)) != len(
        labels
    ):
        return fallback(rows)
    if group in _TIME:
        if not all(_prior(x, group, "环比") for x in labels):
            return fallback(rows)
        if i.limit == 200 and len(rows) > 1:
            if labels != sorted(labels):
                return fallback(rows)
            return _observation(i, _trend(i, rows, group, metric))
    return _observation(i, _grouped(i, rows, group, metric))
