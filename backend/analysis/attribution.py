"""Two-period reconciliation and descriptive (non-causal) evidence."""

from datetime import timedelta

from backend.agent.intent import Intent
from backend.models import Analysis, Chart, Drill, Indicator, NetBridge, Row
from backend.warehouse.generator import END, MAX_REFUND_LAG_DAYS

from .drills import AMOUNTS, refund_evidence
from .measures import UNITS, change, display, indicator, movement
from .reconciliation import compare_batches, net_bridge
from .sandbox import calculate, is_number
from .summary import fallback

_FOCUS = {
    "order_count": ("支付订单数", "实付GMV", "客单价", "退款率"),
    "net_gmv": ("净GMV", "实付GMV", "退款金额", "退款率"),
    "paid_gmv": ("实付GMV", "支付订单数", "客单价", "净GMV"),
    "refund_amount": ("退款金额", "退款率", "实付GMV", "净GMV"),
    "refund_rate": ("退款率", "退款金额", "履约延迟率", "净GMV"),
    "shipping_delay": ("履约延迟率", "平均配送天数", "退款率", "退款金额"),
    "avg_delivery": ("平均配送天数", "履约延迟率", "退款率", "支付订单数"),
}


def _period(row: Row) -> Row | None:
    if not isinstance(row.get("周期"), str) or not row["周期"]:
        return None
    if not all(is_number(row.get(k)) for k in (*AMOUNTS, "支付订单数")):
        return None
    if not all(
        row.get(k) is None or is_number(row[k]) for k in ("退款率", "履约延迟率", "平均配送天数")
    ):
        return None
    aov = calculate("paid / orders", paid=row["实付GMV"], orders=row["支付订单数"])
    return {**row, "客单价": aov}


def _bridge(bridge: NetBridge | None) -> str:
    if bridge is None:
        return "净额与实付、退款未对齐，需复核两期口径。"
    paid = bridge.paid_change_cents / 100
    refunds = -bridge.refund_effect_cents / 100
    net = bridge.change_cents / 100
    return f"实付{movement(paid)}，退款{movement(refunds)}，净额{movement(net)}。"


def _summary(
    i: Intent, base: Row, current: Row, key: Indicator, compare: str, bridge: NetBridge | None
) -> str:
    channel = f"{i.channel}渠道" if i.channel else ""
    scope = " ".join(filter(None, (current["周期"], i.region, channel)))
    name, value = key.label, key.value
    if not is_number(value):
        return f"{scope}，{name}缺少可计算的数值，未推算涨跌。"
    label = f"较 {base['周期']} " if compare == "较基期" else compare
    text = f"{scope}，{name}为 {display(value, key.unit)}{change(key, label)}。"
    if not is_number(base.get(name)) or key.delta is None:
        text += f"{base['周期']} 缺少有效的比较基数。"
    if i.metric == "order_count":
        difference = current["支付订单数"] - base["支付订单数"]
        return text + f"基期支付 {base['支付订单数']:,} 单，本期净变化 {difference:+,} 单。"
    if i.metric == "paid_gmv" and current["客单价"] is not None:
        return (
            text
            + f"本期支付 {current['支付订单数']:,} 单，客单价 {display(current['客单价'], '元')}。"
        )
    if i.metric in {"net_gmv", "refund_amount"}:
        text += _bridge(bridge)
        if is_number(base.get("退款率")) and is_number(current.get("退款率")):
            prior_rate, rate = base["退款率"], current["退款率"]
            if rate != prior_rate:
                text += f"退款率从 {display(prior_rate, '%')} {'升' if rate > prior_rate else '降'}至 {display(rate, '%')}。"
        return text
    related = "退款率" if i.metric == "shipping_delay" else "履约延迟率"
    if is_number(current.get(related)):
        text += f"本期{related}为 {display(current[related], '%')}。"
    return text


def _next_steps(reason: Row | None, batch: Row | None, focus: str) -> tuple[str, list[str]]:
    extra = ""
    steps = []
    if reason:
        extra += f"「{reason['退款原因']}」占本期退款额的 {display(reason['退款额占比'], '%')}。"
        steps.append(f"抽查「{reason['退款原因']}」的退款凭证，并按渠道核对退款单数和金额。")
    if batch:
        sku = f"{batch['SKU']} 批次 {batch['批次']}"
        extra += f"{sku} 分摊了 {display(batch['退款额占比'], '%')} 的退款额"
        if is_number(batch.get("履约延迟率")):
            extra += f"，该组延迟率为 {display(batch['履约延迟率'], '%')}"
        extra += "。"
        steps.insert(0, f"复核 {sku} 的发货和签收记录，与同款其他批次比较履约时长。")
    if focus == "order_count":
        return "", [
            "对照两期各渠道的支付订单数，区分新增与复购买家。",
            "同时查看访客量和支付转化率，判断变化主要发生在哪一步。",
        ]
    if len(steps) < 2:
        steps.append(f"按地区或渠道核对{_FOCUS[focus][0]}的两期差异，并检查支付订单数。")
    if len(steps) < 2:
        steps.append("核对订单在快照日之后是否还有待结算的退款。")
    return extra, steps


def _premise(i: Intent, key: Indicator) -> str:
    if not i.asserted_direction or key.delta is None:
        return ""
    measured = "上升" if key.delta > 0 else "下降" if key.delta < 0 else "持平"
    if measured == i.asserted_direction:
        return ""
    return f"数据未显示{key.label}{i.asserted_direction}，实际{measured}。"


def attribute(i: Intent, rows: list[Row], drills: list[Drill]) -> Analysis:
    if len(rows) != 2 or i.metric not in _FOCUS:
        return fallback(rows)
    base, current = map(_period, rows)
    if not base or not current or base["周期"] == current["周期"]:
        return fallback(rows)
    compare = i.comparison or "环比"
    kpis = [
        indicator(name, current.get(name), base.get(name), base["周期"], compare)
        for name in _FOCUS[i.metric]
    ]
    key = kpis[0]
    candidates = [*AMOUNTS, "退款率", "履约延迟率", "平均配送天数"]
    series = [key.label] + [k for k in candidates if k != key.label and UNITS[k] == key.unit]
    chart = Chart(
        type="bar" if is_number(key.value) and is_number(base.get(key.label)) else "table",
        x="周期",
        series=series,
        unit=key.unit,
        title=f"{key.label} · {compare}对照"
        if not compare.startswith("较")
        else f"{key.label} · {base['周期']} 与 {current['周期']}",
    )
    bridge = None if i.metric == "order_count" else net_bridge(base, current)
    summary = _summary(i, base, current, key, compare, bridge)
    reason, batch = (
        refund_evidence(drills)
        if current["退款金额"] > 0 and i.metric != "order_count"
        else (None, None)
    )
    extra, actions = _next_steps(reason, batch, i.metric)
    if (
        i.metric in {"refund_amount", "refund_rate", "net_gmv"}
        and (END - timedelta(days=MAX_REFUND_LAG_DAYS)).isoformat() < i.start <= END.isoformat()
    ):
        actions.insert(
            0,
            f"本期所有订单的观察时间都不足 {MAX_REFUND_LAG_DAYS} 天，可能还有退款未结算。请在售后观察期结束后复核。",
        )
    return Analysis(
        chart=chart,
        indicators=kpis,
        summary=summary + extra,
        premise_note=_premise(i, key),
        actions=actions,
        bridge=bridge,
        peer=compare_batches(drills, batch),
        caveat=(
            "按下单日统计已支付的非测试订单，退款订单仍计入支付订单数。"
            if i.metric == "order_count"
            else "按下单日归集已结算退款，末期订单仍可能退款。原因与批次的占比不能相加。"
            "这些数据只显示关联，无法单独证明因果关系。"
            if extra
            else "按下单日归集已结算退款，临近快照日的订单可能尚未完成售后。"
        ),
    )
