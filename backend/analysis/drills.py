"""Drill charts and evidence. Never mutate the SQL rows or merge their grains."""

from backend.models import Chart, Drill, Row

from .measures import display, movement
from .sandbox import SandboxError, calculate, is_number, total

AMOUNTS = ["净GMV", "实付GMV", "退款金额"]


def _num(rows: list[Row], *keys: str) -> bool:
    return all(is_number(row.get(k)) for row in rows for k in keys)


def _text(rows: list[Row], *keys: str) -> bool:
    return all(isinstance(row.get(k), str) and 0 < len(row[k]) <= 80 for row in rows for k in keys)


def _contribution(title: str, rows: list[Row], group: str, key: str) -> tuple[Chart, str]:
    orders = key == "订单数变化"
    unit, label = ("单", "支付订单数") if orders else ("元", "净额")
    chart = Chart(type="bar", x=group, series=[key], unit=unit, title=title)
    net = total(row[key] for row in rows)
    if not net:
        if any(row[key] != 0 for row in rows):
            return chart, f"各组增减相抵，{label}总变化为零，不计算贡献占比。"
        return chart, f"各组{label}均持平。"
    main = (max if net > 0 else min)(rows, key=lambda row: row[key])
    part = main[key]
    share = calculate("part * 100 / net", part=part, net=net)
    prefix = f"{main[group]}渠道" if group == "渠道" else str(main[group])
    if group in {"月份", "日期"}:
        prefix += " "
    detail = (
        ("增加 " if part > 0 else "减少 ") + display(abs(part), unit) if orders else movement(part)
    )
    text = f"{prefix}{label}{detail}，占总体净变化的 {display(share, '%')}。"
    if share > 100:
        text += "其他组反向变化抵消了部分变动。"
    return chart, text


def _top(rows: list[Row]) -> Row | None:
    """Use the SQL-supplied denominator. A partial page must not be renormalized."""
    if not rows or not _num(rows, "退款金额"):
        return None
    top = max(rows, key=lambda row: row["退款金额"])
    fraction = top.get("退款额占比")
    if top["退款金额"] <= 0 or not is_number(fraction) or not 0 <= fraction <= 100:
        return None
    return top


def refund_evidence(drills: list[Drill]) -> tuple[Row | None, Row | None]:
    """Find the two distinct current-period slices even if their tab order changes."""
    reason, batch = None, None
    for drill in drills:
        rows = drill.rows
        if not rows or len(rows) > 200:
            continue
        if _text(rows, "退款原因"):
            reason = _top(rows)
        elif _text(rows, "SKU", "批次"):
            batch = _top(rows)
    return reason, batch


def _describe(title: str, rows: list[Row]) -> tuple[Chart, str]:
    table = Chart(type="table", title=title)
    if not rows:
        return table, "当前范围没有明细。"
    if len(rows) > 200:
        return table, "明细超出单次统计上限。"
    for grain in ("月份", "日期"):
        if _text(rows, grain) and _num(rows, "支付订单数") and all(len(row) == 2 for row in rows):
            chart = Chart(type="line", x=grain, series=["支付订单数"], unit="单", title=title)
            peak = max(row["支付订单数"] for row in rows)
            return chart, f"两期所列{grain}中，最高支付订单数为 {display(peak, '单')}。"
        if not (_text(rows, grain) and _num(rows, *AMOUNTS)):
            continue
        chart = Chart(type="line", x=grain, series=AMOUNTS, unit="元", title=title)
        if len(rows) == 1:
            return chart, f"当前只覆盖一个{grain}，无法比较趋势。"
        if grain == "月份" and any(len(row[grain]) != 7 for row in rows):
            return chart, "首尾或交界处含不完整月份，按标注日期核算，不能直接与整月比较。"
        high = max(row["净GMV"] for row in rows)
        leaders = [row[grain] for row in rows if row["净GMV"] == high]
        if len(leaders) == len(rows):
            return chart, f"所列{grain}的净 GMV 均为 {display(high, '元')}。"
        if len(leaders) > 1:
            return (
                chart,
                f"共有 {len(leaders)} 个{grain}并列最高，净 GMV 为 {display(high, '元')}。",
            )
        return chart, f"所列{grain}中，{leaders[0]} 的净 GMV 最高，为 {display(high, '元')}。"
    for key in ("净额变化", "订单数变化"):
        if _num(rows, key):
            for group in ("区域", "渠道", "月份", "日期"):
                if _text(rows, group):
                    return _contribution(title, rows, group, key)
    top = _top(rows)
    if not top:
        if _num(rows, "退款金额") and all(row["退款金额"] == 0 for row in rows):
            return table, "本期退款金额为零，不计算退款构成。"
        return table, "明细见结果表。"
    share = display(top["退款额占比"], "%")
    if _text(rows, "退款原因"):
        complete = (
            2 <= len(rows) <= 6
            and _num(rows, "退款额占比")
            and all(row["退款金额"] > 0 for row in rows)
            and abs(total(row["退款额占比"] for row in rows) - 100) <= 0.04
        )
        chart = Chart(
            type="pie" if complete else "bar",
            x="退款原因",
            series=["退款金额"],
            unit="元",
            title=title,
        )
        return (
            chart,
            f"「{top['退款原因']}」退款 {display(top['退款金额'], '元')}，占本期退款总额的 {share}。",
        )
    if _text(rows, "SKU", "批次"):
        # One SKU may appear in multiple batches. Preserve the full composite key.
        text = f"{top['SKU']} 批次 {top['批次']} 分摊了本期退款额的 {share}。"
        if _num([top], "退款率", "履约延迟率"):
            text += f"该组退款率 {display(top['退款率'], '%')}，履约延迟率 {display(top['履约延迟率'], '%')}。"
        return table, text
    return table, "明细见结果表。"


def describe_drill(title: str, rows: list[Row]) -> tuple[Chart, str]:
    try:
        return _describe(title, rows)
    except SandboxError:
        return Chart(type="table", title=title), "明细超出统计范围，已保留原始结果。"
