"""Separate simulation evidence from the governed report."""

from decimal import Decimal

from backend.agent.intent import Intent
from backend.models import Analysis, Chart, Indicator, Row
from backend.semantic_layer.catalog import by_id


def compare_population(i: Intent, rows: list[Row]) -> Analysis:
    metric = by_id(i.metric).title
    unit = "单" if i.metric == "order_count" else "元"
    measures = ["本期正式", "本期含测试", "测试增量"]
    totals = [sum(Decimal(str(row[key])) for row in rows) for key in measures]
    digits = 0 if unit == "单" else 2
    official, combined, added = (f"{v:,.{digits}f}" for v in totals)
    return Analysis(
        chart=Chart(
            type="bar",
            title=f"{metric} · 口径对照",
            x=i.dimension or "范围",
            series=measures[:2],
            unit=unit,
        ),
        indicators=[
            Indicator(label=key, value=float(value), unit=unit)
            for key, value in zip(measures, totals, strict=True)
        ],
        summary=f"{i.scope}，正式{metric}为 {official} {unit}。计入测试账号后为 {combined} {unit}，多出 {added} {unit}。",
        caveat="含测试账号仅用于模拟对照。正式报表仍排除测试账号，此结果不能写入长期记忆。",
    )
