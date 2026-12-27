"""Named month lists and alternative return reasons must survive SQL compilation."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from backend.agent.attribution import attribution_queries
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.agent.month_selection import MonthSelection
from backend.agent.planner import compile_sql
from backend.config import Settings
from backend.llm import LLMClient
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module", params=[42, 73])
def agent(tmp_path_factory, request):
    settings = Settings(tmp_path_factory.mktemp(f"selection-{request.param}"))
    build_warehouse(settings.warehouse, seed=request.param)
    return Agent(settings, LLMClient(mode="local"))


@pytest.mark.parametrize(
    ("q", "months"),
    [
        ("2025年Q3华东除9月份以外的实付GMV", [7, 8]),
        ("2025年Q3华东除8月外的实付GMV", [7, 9]),
        ("2025年华东2月、6月和8月合计实付GMV", [2, 6, 8]),
        ("2025年上半年华东2月和3月除外实付GMV", [1, 4, 5, 6]),
    ],
)
def test_paid_total_uses_exact_months_not_a_contiguous_span(agent, q, months):
    r = agent.ask(q, memory=False)
    assert r.status == "completed" and len(r.rows) == 1
    with closing(sqlite3.connect(agent.warehouse)) as db:
        paid = db.execute("""
            SELECT o.order_date,o.paid_amount FROM orders o JOIN users u USING(user_id)
            WHERE o.status='paid' AND u.is_test=0 AND u.region='华东'
        """)
        total = sum(
            round(100 * v) for day, v in paid if day[:4] == "2025" and int(day[5:7]) in months
        )
    assert round(100 * r.rows[0]["实付GMV"]) == total
    assert "仅包括" in ground(q, []).prompt
    assert all(f"'2025-{month:02}'" in r.sql for month in months)


def test_months_sorted_no_comparison_created_across_gap(agent):
    net = agent.ask("2025年11月和12月华东净GMV分别为多少？", memory=False)
    assert [row["月份"] for row in net.rows] == ["2025-11", "2025-12"]
    assert net.analysis.indicators[0].delta is not None
    gapped = agent.ask("2025年华东8月、6月和2月按月支付订单数", memory=False)
    assert [row["月份"] for row in gapped.rows] == ["2025-02", "2025-06", "2025-08"]
    assert gapped.analysis.indicators[0].delta is None
    assert "环比" not in gapped.analysis.summary
    assert len(gapped.rows) == 3
    for row in gapped.rows:
        month = int(row["月份"][-2:])
        item = agent.ask(f"2025年{month}月华东支付订单数", memory=False)
        assert row["支付订单数"] == item.rows[0]["支付订单数"]


def test_returns_filter_carries_reason_and_date_axis(agent):
    q = "2025年9月和11月华东因质量问题或者规格不符退款的订单总数分别是多少，按退款日统计"
    r = agent.ask(q, memory=False)
    assert r.status == "completed"
    with closing(sqlite3.connect(agent.warehouse)) as db:
        rows = db.execute("""
            SELECT r.refund_date,r.reason
            FROM refunds r JOIN orders o USING(order_id) JOIN users u USING(user_id)
            WHERE u.region='华东' AND u.is_test=0 AND o.status='paid'
        """).fetchall()
    expected = []
    for period in ("2025-09", "2025-11"):
        count = sum(
            day.startswith(period) and reason in ("质量问题", "规格不符") for day, reason in rows
        )
        if count:
            expected.append({"月份": period, "退款单数": count})
    assert r.rows == expected
    assert "按实际退款日" in r.analysis.caveat
    assert "质量问题或规格不符" in r.analysis.caveat
    assert "refunds.reason IN ('质量问题', '规格不符')" in ground(q, []).prompt
    assert "退款仅计至" not in r.analysis.summary


@pytest.mark.parametrize(
    ("q", "selected"),
    [
        ("质量问题或规格不符", ["质量问题", "规格不符"]),
        ("履约延迟或无理由", ["履约延迟", "无理由"]),
        ("规格不符或者无理由或质量问题", ["规格不符", "无理由", "质量问题"]),
    ],
)
def test_multiple_causes_use_any_of_the_selected_return_categories(agent, q, selected):
    r = agent.ask("2025年Q4华东因" + q + "退款金额", memory=False)
    assert r.status == "completed" and len(r.rows) == 1
    single = [
        agent.ask("2025年Q4华东因" + v + "退款金额", memory=False).rows[0]["退款金额"]
        for v in selected
    ]
    assert round(sum(single), 2) == r.rows[0]["退款金额"]
    assert r.metric_id == "refund_amount" and r.dimension == ""


@pytest.mark.parametrize(
    "question",
    [
        "2025年Q4除8月以外的支付订单数",
        "2025年Q3除7月和8月和9月以外净GMV",
        "2025年2月和2月净GMV分别多少",
        "2025年2月和13月合计退款率",
        "2025年2月和3月华东净GMV",
        "2025年2月和3月的净GMV分别同比",
        "2025年11月和12月复购用户的净GMV合计",
        "2025年2月和5月各自的高价值客户数",
        "2025年2月和5月各自的活动支出",
        "2025年11月和12月合计的华东次月留存率",
        "2025年1月至5月和8月合计净GMV",
        "2025年1月和2月至5月合计净GMV",
        "2024年至2025年11月和12月合计支付订单数",
        "2025年1月或2月合计金额",
        "2025年12月和11月分别按季度实付GMV",
        "2025年1月和3月份分别按天净GMV",
        "2025年华东1月和2月分别按周看退款率",
        "2025年Q4华东因质量问题和规格不符退款订单数",
        "2025年Q4因质量问题或价格问题退款金额",
        "2025年Q4因无理由或者无理由退款金额",
        "退款原因为规格不符或者质量问题，分别看退款金额",
        "2025年1月和2月上旬分别看退款单数",
    ],
)
def test_mixed_grains_or_invalid_lists_must_not_widen_the_request(question):
    with pytest.raises(Clarify):
        prepared = ground(question, [])
        compile_sql(prepared.intent, prepared.context)


@pytest.mark.parametrize("value", [(2, True), (2, "8"), (0,), (), (10.0,), ("1 OR 1=1",), [2, 3]])
def test_validate_months_on_constructed_intents(value):
    g = ground("2025年实付GMV", [])
    with pytest.raises(Clarify):
        compile_sql(replace(g.intent, months=MonthSelection(value)), g.context)
    with pytest.raises(Clarify):
        attribution_queries(replace(g.intent, months=MonthSelection(value), attribution=True))


@pytest.mark.parametrize(
    "value",
    [
        (),
        ("质量问题", "其他"),
        ("无理由", "无理由"),
        ["无理由", "规格不符"],
        ("质量问题", None),
        False,
    ],
)
def test_validate_alternative_causes_before_sql_generation(value):
    g = ground("华东退款金额", [])
    with pytest.raises(Clarify):
        compile_sql(replace(g.intent, reason=value), g.context)
