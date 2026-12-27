"""Typed chart evidence that can be reconstructed from the approved SQL rows."""

import re
from decimal import Decimal

from backend.models import BatchComparison, BatchStats, Drill, NetBridge, Row

from .sandbox import calculate, is_number


def _ledger(row: Row) -> tuple[int, int, int] | None:
    amounts = []
    for field in ("实付GMV", "退款金额", "净GMV"):
        value = row.get(field)
        if not is_number(value):
            return None
        # Only exact cent amounts can be shown in the cash reconciliation.
        cents = Decimal(str(value)) * 100
        if cents != int(cents) or abs(cents) > 10**14:
            return None
        amounts.append(int(cents))
    paid, refunds, net = amounts
    if paid < 0 or refunds < 0 or paid - refunds != net:
        return None
    return paid, refunds, net


def net_bridge(base: Row, current: Row) -> NetBridge | None:
    """An increase in refunds has a negative effect on net receipts."""
    opening, closing = _ledger(base), _ledger(current)
    if not opening or not closing:
        return None
    labels = base.get("周期"), current.get("周期")
    if labels[0] == labels[1] or not all(
        isinstance(v, str) and v.strip() and len(v) <= 70 for v in labels
    ):
        return None
    return NetBridge(
        prior=labels[0],
        current=labels[1],
        opening_cents=opening[2],
        paid_change_cents=closing[0] - opening[0],
        refund_effect_cents=opening[1] - closing[1],
        closing_cents=closing[2],
        change_cents=closing[2] - opening[2],
    )


def _batch(row: Row) -> BatchStats | None:
    batch = row.get("批次")
    if not isinstance(batch, str) or not re.fullmatch(r"[A-Z][0-9]{2}Q[1-4]", batch):
        return None
    orders, refunded, delayed = (row.get(key) for key in ("支付订单数", "退款单数", "延迟单数"))
    if not all(type(v) is int and 0 <= v <= 10**10 for v in (orders, refunded, delayed)):
        return None
    if not orders or max(refunded, delayed) > orders:
        return None
    days = row.get("平均配送天数")
    if not is_number(days) or days < 0:
        return None
    refund_rate = calculate("100 * n / orders", n=refunded, orders=orders)
    delay_rate = calculate("100 * n / orders", n=delayed, orders=orders)
    if not all(is_number(row.get(k)) for k in ("退款率", "履约延迟率")):
        return None
    if row["退款率"] != refund_rate or row["履约延迟率"] != delay_rate:
        return None
    return BatchStats(
        batch=batch,
        orders=orders,
        refunded=refunded,
        delayed=delayed,
        refund_rate=refund_rate,
        delay_rate=delay_rate,
        mean_days=days,
    )


def compare_batches(drills: list[Drill], top: Row | None) -> BatchComparison | None:
    """Compare the largest refund allocation with the largest peer by paid orders.

    Both observations must share the SKU and the actual quarter encoded in
    the lot number. A second quarter is not a contemporaneous control.
    """
    if not top or not isinstance(top.get("SKU"), str) or not top["SKU"].strip():
        return None
    focus = _batch(top)
    if not focus:
        return None
    candidates = [
        drill
        for drill in drills
        if drill.title == "批次与商品" and 1 < len(drill.rows) < 200 and top in drill.rows
    ]
    if len(candidates) != 1:
        return None
    peers: list[BatchStats] = []
    seen = set()
    for row in candidates[0].rows:
        if row.get("SKU") != top["SKU"]:
            continue
        sample = _batch(row)
        if not sample or sample.batch in seen:
            return None
        seen.add(sample.batch)
        if sample.batch != focus.batch and sample.batch[1:] == focus.batch[1:]:
            peers.append(sample)
    if not peers:
        return None
    peer = min(peers, key=lambda p: (-p.orders, p.batch))
    return BatchComparison(
        sku=top["SKU"],
        focus=focus,
        peer=peer,
        refund_gap_pp=calculate("a-b", a=focus.refund_rate, b=peer.refund_rate),
        delay_gap_pp=calculate("a-b", a=focus.delay_rate, b=peer.delay_rate),
        delivery_gap_days=calculate("a-b", a=focus.mean_days, b=peer.mean_days),
    )
