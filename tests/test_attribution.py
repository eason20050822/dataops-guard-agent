"""Attribution must reconcile in cents, even on a one-cent partial refund."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from backend.agent.attribution import attribution_queries, trend_query
from backend.agent.intent import Clarify, Intent
from backend.guardrails import execute_readonly, guard_sql
from backend.warehouse import ensure_warehouse
from backend.warehouse.schema import SCHEMA

_QUARTER = Intent(
    metric="net_gmv",
    start="2025-10-01",
    end="2025-12-31",
    region="华东",
    attribution=True,
    comparison="环比",
)


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ensure_warehouse(tmp_path_factory.mktemp("attribution") / "warehouse.sqlite3")


def _read(db, query):
    sql = guard_sql(query)
    assert sql.endswith("LIMIT 200")
    return execute_readonly(db, sql)


def _run(db, intent):
    queries = attribution_queries(intent)
    assert len(queries) == 4
    assert [title for title, _ in queries[2:]] == ["退款原因", "批次与商品"]
    return [_read(db, sql) for _, sql in queries]


def _money(row, key):
    return Decimal(str(row[key]))


def _total(rows, key):
    return sum(_money(row, key) for row in rows)


@pytest.mark.parametrize(
    ("intent", "first", "last", "dimension"),
    [
        (_QUARTER, "2025-07-01", "2025-09-30", "渠道"),
        (replace(_QUARTER, start="2025-11-01"), "2025-09-01", "2025-10-31", "渠道"),
        (replace(_QUARTER, region="", channel="广告"), "2025-07-01", "2025-09-30", "区域"),
        (replace(_QUARTER, comparison="同比", channel="广告"), "2024-10-01", "2024-12-31", "月份"),
        (
            replace(_QUARTER, start="2025-01-01", end="2025-03-31"),
            "2024-10-01",
            "2024-12-31",
            "渠道",
        ),
        (
            replace(_QUARTER, start="2025-02-01", end="2025-02-28", comparison="同比"),
            "2024-02-01",
            "2024-02-29",
            "渠道",
        ),
        (replace(_QUARTER, region="", start="2025-01-01"), "2024-01-01", "2024-12-31", "区域"),
        (replace(_QUARTER, start="2025-07-01", channel="推荐"), "2025-01-01", "2025-06-30", "月份"),
        (replace(_QUARTER, start="2025-10-03", channel="社交"), "2025-07-05", "2025-10-02", "月份"),
    ],
)
def test_all_views_reconcile(snapshot, intent, first, last, dimension):
    (prior, current), parts, reasons, batches = _run(snapshot, intent)
    # Independent, parameterized control query at order grain, no planner helpers.
    with closing(sqlite3.connect(f"{snapshot.as_uri()}?mode=ro", uri=True)) as raw:
        for row, bounds in ((prior, (first, last)), (current, (intent.start, intent.end))):
            ref = raw.execute(
                """
                SELECT ROUND(SUM(o.paid_amount),2), ROUND(SUM(IFNULL(r.amount,0)),2),
                       ROUND(SUM(o.paid_amount - IFNULL(r.amount,0)),2), COUNT(*),
                       ROUND(100.0 * COUNT(r.order_id)/COUNT(*),2),
                       ROUND(100.0 * SUM(CASE WHEN o.delivery_days>7 THEN 1 ELSE 0 END)/COUNT(*),2),
                       ROUND(AVG(o.delivery_days),2)
                FROM users u JOIN orders o USING(user_id) LEFT JOIN refunds r USING(order_id)
                WHERE o.order_date BETWEEN ? AND ? AND o.status='paid' AND NOT u.is_test
                    AND u.region=COALESCE(?,u.region) AND u.channel=COALESCE(?,u.channel)
            """,
                (*bounds, intent.region or None, intent.channel or None),
            ).fetchone()
            assert tuple(row.values())[1:] == ref
    assert dimension in parts[0]
    assert _total(parts, "上期净GMV") == _money(prior, "净GMV")
    assert _total(parts, "本期净GMV") == _money(current, "净GMV")
    assert _total(parts, "净额变化") == _money(current, "净GMV") - _money(prior, "净GMV")
    assert _total(parts, "新增退款额") == _money(current, "退款金额") - _money(prior, "退款金额")
    for view in (reasons, batches):
        assert _total(view, "退款金额") == _money(current, "退款金额")
        assert [r["退款金额"] for r in view] == sorted((r["退款金额"] for r in view), reverse=True)
        assert sum(r["退款额占比"] for r in view) == pytest.approx(100, abs=0.0051 * len(view))
    if dimension == "月份":
        assert [r["月份"] for r in parts] == sorted({r["月份"] for r in parts})
        assert intent.start[:7] <= parts[0]["月份"] <= parts[-1]["月份"] <= intent.end[:7]


def test_discover_anomaly_from_data(snapshot):
    (prior, now), parts, reasons, batches = _run(snapshot, _QUARTER)
    assert [prior["周期"], now["周期"]] == ["2025 Q3", "2025 Q4"]
    assert now["实付GMV"] > prior["实付GMV"]
    assert now["净GMV"] < prior["净GMV"]
    assert now["退款率"] > prior["退款率"] + 20
    assert parts[0]["净额变化"] == min(row["净额变化"] for row in parts)
    assert reasons[0]["退款原因"] == "履约延迟"
    assert (batches[0]["SKU"], batches[0]["批次"]) == ("AX-17", "E25Q4")
    assert batches[0]["退款额占比"] > 70
    assert batches[0]["平均配送天数"] > 7
    for _, sql in attribution_queries(_QUARTER):
        assert "AX-17" not in sql and "E25Q4" not in sql


@pytest.mark.parametrize("comparison", ["同比", "环比"])
def test_trend_uses_only_two_actual_windows(snapshot, comparison):
    intent = replace(_QUARTER, comparison=comparison, channel="广告")
    title, sql = trend_query(intent)
    assert title == "逐月拆解"
    rows = _read(snapshot, sql)
    assert list(rows[0]) == [
        "月份",
        "实付GMV",
        "退款金额",
        "净GMV",
        "支付订单数",
        "退款率",
        "履约延迟率",
    ]
    prior = (
        ["2024-10", "2024-11", "2024-12"]
        if comparison == "同比"
        else ["2025-07", "2025-08", "2025-09"]
    )
    assert [r["月份"] for r in rows] == prior + ["2025-10", "2025-11", "2025-12"]
    summary, parts, _, _ = _run(snapshot, intent)
    for index, total in enumerate(summary):
        for key in ("实付GMV", "退款金额", "净GMV", "支付订单数"):
            assert _total(rows[index * 3 : index * 3 + 3], key) == _money(total, key)
    for i, part in enumerate(parts):
        assert part["上期净GMV"] == rows[i]["净GMV"]
        assert part["本期净GMV"] == rows[i + 3]["净GMV"]


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    path = tmp_path_factory.mktemp("single_cent") / "tiny.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        db.executescript("""
            INSERT INTO users VALUES
              (1,'2024-01-01','华东','广告',0,'p1','e1'),
              (2,'2024-01-01','华东','广告',1,'p2','e2'),
              (3,'2024-01-01','华南','自然',0,'p3','e3');
            INSERT INTO campaigns VALUES (1,'测试','广告','2025-01-01','2025-03-31',1);
            INSERT INTO products VALUES
              (1,'A','一','家居',0.01), (2,'B','二','家居',0.01), (3,'C','三','家居',0.01);
            INSERT INTO orders VALUES
              (1,3,'2025-01-01','paid',1.00,1,3),
              (2,1,'2025-01-02','paid',0.04,1,7),
              (3,2,'2025-01-02','paid',3.00,1,9),
              (4,1,'2025-01-02','cancelled',0,1,0),
              (5,1,'2025-01-03','paid',1.00,1,8), (6,1,'2025-01-04','paid',0.04,1,3);
            INSERT INTO order_items VALUES
              (1,1,1,1,1.00,'X'), (2,2,1,1,0.01,'X'), (3,2,2,1,0.01,'X'),
              (4,2,3,2,0.01,'X'), (5,3,1,1,3.00,'X'), (6,4,2,1,0.02,'X'), (7,5,1,1,1.00,'X'),
              (8,6,1,1,0.01,'X'), (9,6,2,1,0.01,'X'), (10,6,3,2,0.01,'X');
            INSERT INTO refunds VALUES (1,2,'2025-02-13',0.01,'无理由'),(2,3,'2025-01-03',3,'无理由'),
              (3,6,'2025-01-05',0.02,'规格不符');
        """)
    return path


def test_one_cent_goes_to_largest_remainder_and_zero_sales_have_null_rates(tiny):
    intent = replace(_QUARTER, start="2025-01-02", end="2025-01-02")
    (prior, now), _, reasons, batches = _run(tiny, intent)
    assert prior["周期"] == "2025-01-01"
    assert prior["支付订单数"] == prior["净GMV"] == 0
    assert prior["退款率"] is prior["履约延迟率"] is prior["平均配送天数"] is None
    assert now["支付订单数"] == 1 and now["退款率"] == 100 and now["履约延迟率"] == 0
    assert now["净GMV"] == 0.03
    assert reasons == [{"退款原因": "无理由", "退款单数": 1, "退款金额": 0.01, "退款额占比": 100}]
    assert [(row["SKU"], row["退款金额"]) for row in batches] == [("C", 0.01), ("A", 0), ("B", 0)]


def test_tied_fractional_remainders_use_stable_line_order(tiny):
    intent = replace(_QUARTER, start="2025-01-04", end="2025-01-04")
    _, _, _, batches = _run(tiny, intent)
    # Shares A=0.5, B=0.5, C=1 cent. A occurs before B and gets the spare cent.
    assert [(row["SKU"], row["退款金额"]) for row in batches] == [
        ("A", 0.01),
        ("C", 0.01),
        ("B", 0),
    ]


def test_zero_refunds_have_no_reason_or_percentage(tiny):
    (_, now), _, reasons, batches = _run(
        tiny, replace(_QUARTER, start="2025-01-03", end="2025-01-03")
    )
    assert now["退款率"] == 0 and now["履约延迟率"] == 100
    assert reasons == []
    assert batches[0]["退款额占比"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"region": "华南' OR 1=1"},
        {"channel": "测试"},
        {"category": "家居"},
        {"sku": "AX-17"},
        {"metric": "buyers"},
        {"comparison": "其他"},
        {"start": "2025-01-01' OR 1=1"},
        {"start": "2025-02-29"},
        {"start": "2025-12-31", "end": "2025-10-01"},
        {"start": "2023-12-31"},
        {"end": "2026-03-01"},
        {"start": "2024-11-01", "comparison": "同比"},
        {"start": "2024-01-01", "end": "2024-02-29"},
    ],
)
def test_scope_must_be_authorized_and_periods_complete(overrides):
    for compile_plan in (attribution_queries, trend_query):
        with pytest.raises(Clarify):
            compile_plan(replace(_QUARTER, **overrides))
