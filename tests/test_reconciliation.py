"""Audit numbers on the two derived views using independent order-level data."""

import sqlite3
from contextlib import closing
from decimal import ROUND_HALF_UP, Decimal

import pytest

from backend.agent.attribution import attribution_queries
from backend.agent.intent import Intent
from backend.analysis import analyze
from backend.analysis.reconciliation import compare_batches, net_bridge
from backend.guardrails import execute_readonly, guard_sql
from backend.models import Chart, Drill
from backend.warehouse import build_warehouse


def _row(label, paid, refunds, net):
    return {"周期": label, "实付GMV": paid, "退款金额": refunds, "净GMV": net, "支付订单数": 1}


@pytest.mark.parametrize(
    ("opening", "closing", "paid", "effect", "change"),
    [
        ((1.03, 0.01, 1.02), (1.04, 0.03, 1.01), 1, -2, -1),
        ((3, 1.5, 1.5), (2.5, 0, 2.5), -50, 150, 100),
        ((0, 0, 0), (0, 0, 0), 0, 0, 0),
        ((4, 3, 1), (3, 2, 1), -100, 100, 0),
        ((1, 2, -1), (0, 1.01, -1.01), -100, 99, -1),
        ((5, 4.5, 0.5), (1, 0.5, 0.5), -400, 400, 0),
        ((99_999_999_999.99, 0, 99_999_999_999.99), (100_000_000_000, 0, 100_000_000_000), 1, 0, 1),
    ],
)
def test_cash_effects_are_exact_cents(opening, closing, paid, effect, change):
    result = net_bridge(_row("甲", *opening), _row("乙", *closing))
    assert result
    assert (result.paid_change_cents, result.refund_effect_cents, result.change_cents) == (
        paid,
        effect,
        change,
    )
    assert result.opening_cents + paid + effect == result.closing_cents
    assert result.closing_cents - result.opening_cents == change


@pytest.mark.parametrize(
    "invalid",
    [
        {"周期": None},
        {"周期": "甲"},
        {"周期": " "},
        {"周期": "长" * 71},
        {"实付GMV": 1.001, "净GMV": 1.001},
        {"退款金额": -1, "净GMV": 2},
        {"实付GMV": -1, "净GMV": -1},
        {"实付GMV": 10**13, "净GMV": 10**13},
        {"实付GMV": True},
        {"退款金额": None},
        {"净GMV": float("inf")},
        {"净GMV": 1.01},
    ],
)
def test_no_bridge_on_unreconciled_or_non_cent_input(invalid):
    base = _row("甲", 1, 0, 1)
    current = {**_row("乙", 1, 0, 1), **invalid}
    assert net_bridge(base, current) is None
    assert net_bridge(current, base) is None


def test_equal_errors_in_both_periods_are_not_allowed_to_cancel():
    rows = [_row("甲", 101, 21, 81), _row("乙", 100, 15, 86)]
    result = analyze(Intent("net_gmv", attribution=True), rows, [])
    assert result.bridge is None and "未对齐" in result.summary


def _batch(code="E25Q4", count=20, sku="AX-17"):
    return {
        "SKU": sku,
        "批次": code,
        "支付订单数": count,
        "退款单数": count // 2,
        "延迟单数": count // 4,
        "退款率": 50.0,
        "履约延迟率": 25.0,
        "平均配送天数": 5.0,
    }


def _drill(*rows):
    return Drill(title="批次与商品", sql="SELECT 1", rows=list(rows), chart=Chart(type="table"))


def test_peer_is_largest_contemporaneous_sample_of_the_same_sku():
    target = _batch()
    smaller = _batch("A25Q4", 4)
    other = _batch("X25Q4", 300, "ZZ-05")
    older = _batch("N24Q4", 400)
    elected = {**_batch("B25Q4", 40), "退款单数": 24, "退款率": 60, "平均配送天数": 7.61}
    rows = [target, smaller, other, older, _batch("Z25Q4", 40), elected]
    for order in (rows, rows[::-1]):
        p = compare_batches([_drill(*order)], target)
        assert p and p.peer.batch == "B25Q4" and p.peer.orders == 40
        assert (p.refund_gap_pp, p.delay_gap_pp, p.delivery_gap_days) == (-10, 0, -2.61)


@pytest.mark.parametrize(
    "invalid",
    [
        {"批次": "E25Q4"},
        {"批次": "N25Q3"},
        {"批次": "N24Q4"},
        {"批次": "N２５Q4"},
        {"批次": "N25Q5"},
        {"SKU": "AB-18"},
        {"支付订单数": 0},
        {"支付订单数": -1},
        {"退款单数": 21},
        {"延迟单数": -2},
        {"退款单数": 1.5},
        {"退款率": None},
        {"履约延迟率": 25.1},
        {"平均配送天数": -1},
        {"平均配送天数": "五"},
    ],
)
def test_no_peer_for_invalid_counts_incomparable_lots_or_inconsistent_rates(invalid):
    target = _batch()
    assert compare_batches([_drill(target, {**_batch("N25Q4"), **invalid})], target) is None


def test_peer_requires_clear_lineage_and_complete_results():
    target = _batch()
    peer = _batch("N25Q4")
    correct = _drill(target, peer)
    assert compare_batches([correct], None) is None
    assert compare_batches([correct], {**target, "SKU": ""}) is None
    assert compare_batches([correct], _batch("X25Q4")) is None
    assert compare_batches([correct, correct], target) is None
    assert compare_batches([_drill(target, peer, peer)], target) is None
    assert compare_batches([_drill(target, peer, *[_batch(sku="x")] * 198)], target) is None
    assert compare_batches([_drill(target)], target) is None
    assert compare_batches([correct.model_copy(update={"title": "其他"})], target) is None
    # JSON booleans are not rates, even though Python equates False and 0.
    assert compare_batches([correct], {**target, "退款单数": 0, "退款率": False}) is None


@pytest.mark.parametrize("seed", [42, 73])
def test_independent_control_uses_actual_paid_orders_and_counts_unique_peers(tmp_path, seed):
    path = build_warehouse(tmp_path / f"evidence-{seed}.sqlite3", seed)
    intent = Intent(
        "net_gmv",
        start="2025-10-01",
        end="2025-12-31",
        region="华东",
        comparison="环比",
        attribution=True,
    )
    queries = attribution_queries(intent)
    totals, _, _, lines = [execute_readonly(path, guard_sql(sql)) for _, sql in queries]
    result = analyze(intent, totals, [_drill(*lines)])
    p, b = result.peer, result.bridge
    assert p and b and p.sku == "AX-17" and p.focus.batch == "E25Q4" and p.peer.batch == "N25Q4"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        orders = db.execute("""
            SELECT o.order_id, o.order_date, o.paid_amount, COALESCE(r.amount,0), o.delivery_days
            FROM orders o JOIN users u USING(user_id) LEFT JOIN refunds r USING(order_id)
            WHERE o.status='paid' AND u.is_test=0 AND u.region='华东'
              AND o.order_date BETWEEN '2025-07-01' AND '2025-12-31'
        """).fetchall()
        before, after = [
            [r for r in orders if (r[1] >= "2025-10-01") == now] for now in [False, True]
        ]

        def cents(rows, field):
            return sum(int(Decimal(str(r[field])) * 100) for r in rows)

        assert (b.opening_cents, b.closing_cents) == tuple(
            cents(rows, 2) - cents(rows, 3) for rows in (before, after)
        )
        assert b.refund_effect_cents == cents(before, 3) - cents(after, 3)
        assert b.paid_change_cents == cents(after, 2) - cents(before, 2)
        for sample in [p.focus, p.peer]:
            ids = {
                r[0]
                for r in db.execute(
                    """
                SELECT order_id FROM order_items JOIN products USING(product_id)
                WHERE sku=? AND batch_no=?""",
                    (p.sku, sample.batch),
                )
            }
            paid = [r for r in after if r[0] in ids]
            assert sample.orders == len(paid)
            assert sample.delayed == sum(r[4] > 7 for r in paid)
            assert sample.refunded == sum(r[3] > 0 for r in paid)
            days = Decimal(sum(r[4] for r in paid)) / len(paid)
            assert Decimal(str(sample.mean_days)) == days.quantize(
                Decimal(".01"), rounding=ROUND_HALF_UP
            )
    if seed == 42:
        assert b.change_cents == -7595027
        assert (p.focus.orders, p.focus.refunded, p.focus.delayed) == (466, 376, 433)
        assert (p.peer.orders, p.peer.refunded, p.peer.delayed) == (57, 5, 1)
        assert (p.refund_gap_pp, p.delay_gap_pp, p.delivery_gap_days) == (71.92, 91.17, 7.41)
