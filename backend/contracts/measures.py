"""Metric algebra, independent of the SQL generator, ordered by business family.

The verifier checks expression trees. For ratios the location of the scale
factor matters in SQLite (integer division). SUM(DISTINCT amount) is never a
substitute for reducing a fact to its primary key.
"""

from backend.agent.intent import Clarify

PAID = "orders.paid_amount"
RETURNED = "COALESCE(refunds.amount, 0)"
VALID = f"{RETURNED} < {PAID}"
SALES = "order_items.quantity * order_items.unit_price"
COST = "order_items.quantity * products.unit_cost"
MARGIN = "order_items.quantity * (order_items.unit_price - products.unit_cost)"
SPEND_CENTS = "SUM(CAST(ROUND(orders.paid_amount * 100) AS INTEGER))"
COUNT_ORDERS = ("COUNT(*)", "COUNT(orders.order_id)", "COUNT(DISTINCT orders.order_id)")
BUYERS = ("COUNT(DISTINCT orders.user_id)", "COUNT(DISTINCT users.user_id)")


def _fraction(top: str, bottom: str, *, percent: bool = False) -> tuple[str, ...]:
    # A numerator of integer counts requires real arithmetic before division.
    return tuple(
        f"{n} / {d}"
        for d in (f"NULLIF({bottom}, 0)", bottom)
        for n in ((f"100.0 * {top}", f"CAST({top} AS REAL) * 100") if percent else (top,))
    )


def _indicator(predicate: str, *, nullable: bool = False) -> tuple[str, ...]:
    # AVG(NULL) removes the fact from the denominator. A missing refund is
    # a non-event, so on a nullable predicate the ELSE 0 is mandatory.
    case = f"CASE WHEN {predicate} THEN 1 ELSE 0 END"
    return (
        f"100.0 * AVG({case})",
        *((f"100.0 * AVG({predicate})",) if not nullable else ()),
        *_fraction(f"SUM({case})", "COUNT(*)", percent=True),
    )


def _rate(counts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        formula
        for top in counts
        for bottom in COUNT_ORDERS[:2]
        for formula in _fraction(top, bottom, percent=True)
    )


_REFUNDS = ("COUNT(refunds.refund_id)", "COUNT(refunds.order_id)", "COUNT(refunds.amount)")
_TICKETS = ("COUNT(support_tickets.ticket_id)", "COUNT(support_tickets.order_id)")
_FULL = f"refunds.amount >= {PAID}"

MEASURES = {
    "paid_gmv": (f"SUM({PAID})",),
    "valid_gmv": (f"SUM({PAID})",),
    "net_gmv": (
        f"SUM({PAID} - {RETURNED})",
        f"SUM({PAID}) - SUM({RETURNED})",
        f"SUM({PAID}) - COALESCE(SUM(refunds.amount), 0)",
    ),
    "aov": (f"AVG({PAID})", *_fraction(f"SUM({PAID})", "COUNT(*)")),
    "valid_aov": (f"AVG({PAID})", *_fraction(f"SUM({PAID})", "COUNT(*)")),
    "arppu": tuple(x for d in BUYERS for x in _fraction(f"SUM({PAID})", d)),
    "order_count": COUNT_ORDERS,
    "valid_orders": COUNT_ORDERS,
    "buyers": BUYERS,
    "refund_amount": (f"SUM({RETURNED})", "COALESCE(SUM(refunds.amount), 0)"),
    "refund_orders": _REFUNDS,
    "refund_rate": _rate(_REFUNDS) + _indicator("refunds.refund_id IS NOT NULL"),
    "refund_ratio": _fraction(f"SUM({RETURNED})", f"SUM({PAID})", percent=True),
    "full_refunds": (f"SUM(CASE WHEN {_FULL} THEN 1 ELSE 0 END)",),
    "full_refund_rate": _indicator(_FULL, nullable=True),
    "shipping_delay": _indicator("orders.delivery_days > 7"),
    "cancel_rate": _indicator("orders.status = 'cancelled'"),
    "avg_delivery": ("AVG(orders.delivery_days)",),
    "ticket_count": _TICKETS + ("COUNT(*)", "COUNT(DISTINCT support_tickets.ticket_id)"),
    "ticket_rate": _rate(_TICKETS),
    "resolution": ("AVG(support_tickets.resolution_hours)",),
    "satisfaction": ("AVG(support_tickets.satisfaction)",),
    "units": ("SUM(order_items.quantity)",),
    "item_gmv": (f"SUM({SALES})",),
    "gross_profit": (f"SUM({MARGIN})", f"SUM({SALES} - {COST})", f"SUM({SALES}) - SUM({COST})"),
    "margin_rate": _fraction(f"SUM({MARGIN})", f"SUM({SALES})", percent=True),
    "visits": ("SUM(daily_traffic.visits)",),
    "visitors": ("SUM(daily_traffic.visitors)",),
    "traffic_orders": ("SUM(daily_traffic.conversions)",),
    "conversion": _fraction(
        "SUM(daily_traffic.conversions)", "SUM(daily_traffic.visitors)", percent=True
    ),
    "new_users": ("COUNT(*)", "COUNT(users.user_id)", "COUNT(DISTINCT users.user_id)"),
    "campaign_spend": ("SUM(campaigns.spend)",),
    # Virtual columns below are admitted only after verifying the reduction stage.
    "campaign_roi": _fraction("SUM(COALESCE(ledger.revenue, 0))", "SUM(campaigns.spend)"),
    "high_value": ("COUNT(*)", "COUNT(ledger.customer)", "COUNT(DISTINCT ledger.customer)"),
    "repeat_rate": _indicator("ledger.purchases >= 2"),
    "retention": _fraction(
        "COUNT(DISTINCT orders.user_id)", "COUNT(DISTINCT users.user_id)", percent=True
    ),
}


def measures(metric: str) -> tuple[str, ...]:
    try:
        return MEASURES[metric]
    except KeyError as exc:
        raise Clarify("当前指标缺少可核验的聚合口径。") from exc
