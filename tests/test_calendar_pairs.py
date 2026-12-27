"""A named reference must never be replaced by an adjacent interval."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta

import pytest

from backend.agent.attribution import attribution_queries, trend_query
from backend.agent.calendar_pairs import Reference
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.config import Settings
from backend.llm import LLMClient
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module", params=[42, 73])
def agent(tmp_path_factory, request):
    settings = Settings(tmp_path_factory.mktemp(f"pair-{request.param}"))
    build_warehouse(settings.warehouse, seed=request.param)
    return Agent(settings, LLMClient(mode="local"))


@pytest.mark.parametrize(
    ("question", "reference", "label"),
    [
        ("2025年1月份华南实付GMV与2024年12月比较", ("2024-12-01", "2024-12-31"), "环比"),
        ("2025年1月华南实付GMV环比12月", ("2024-12-01", "2024-12-31"), "环比"),
        ("2025年Q1华东净GMV环比Q4", ("2024-10-01", "2024-12-31"), "环比"),
        ("2025年Q4华东净GMV相比Q3", ("2025-07-01", "2025-09-30"), "环比"),
        ("2025年第四季度华东退款额较2024年第四季度增长多少", ("2024-10-01", "2024-12-31"), "同比"),
        ("2025年11月华东净GMV同比11月", ("2024-11-01", "2024-11-30"), "同比"),
        ("2025年12月华南退款率较2月", ("2025-02-01", "2025-02-28"), "较基期"),
        ("2025年12月退款金额较2024年2月", ("2024-02-01", "2024-02-29"), "较基期"),
        ("2024年3月净GMV对比上月同期", ("2024-02-01", "2024-02-29"), "环比"),
        ("2024年3月29日净GMV较上月同期", ("2024-02-29", "2024-02-29"), "较上月同期"),
        ("2025年1月上旬净GMV比上个月的同期", ("2024-12-01", "2024-12-10"), "较上月同期"),
    ],
)
def test_reference_is_typed_and_labeled(question, reference, label):
    intent = ground(question, []).intent
    assert intent.reference == Reference(*(date.fromisoformat(day) for day in reference))
    assert intent.attribution and intent.comparison == label


@pytest.mark.parametrize(
    "question",
    [
        "2025年11月华东净GMV与8月环比",
        "2025年1月华东净GMV对比12月",
        "2025年11月华东净GMV对比2025年11月",
        "2025年Q4华东净GMV环比Q1",
        "2025年Q1华南净GMV对比2023年Q4",
        "2025年Q3华南净GMV相比Q5",
        "2025年12月华东支付订单数对比13月",
        "2025年Q3华东退款率对比6月",
        "2025年12月4号到31号华东实付GMV较上月同期",
        "2025年11月至12月净GMV较上月同期",
        "2024年1月净GMV对比上月同期",
        "2025年11月华东净GMV对比10月和8月",
        "2025年11月华东净GMV与10月同比",
        "2025年11月华东净GMV对比10月4日",
        "2025年11月上旬华东净GMV对比10月上旬",
        "2025年Q4华东按季度净GMV相比Q2",
        "2025年12月华东有效GMV较10月",
        "2025年12月15号至30号净GMV对比上月同期同比",
        "2025年12月净GMV与上月同期及去年同期比较",
        "2025年11月净GMV对比上月同期和上月同期",
        "2025年11月净GMV比上月同期更多，上个30天相比如何",
        "2025年11月华东净GMV与10月比较加9月",
    ],
)
def test_conflicting_or_partial_period_does_not_run(question):
    with pytest.raises(Clarify):
        ground(question, [])


def test_non_adjacent_quarters_have_no_intervening_sales(agent):
    r = agent.ask("2025年Q4华东净GMV相比Q2增长了多少？", memory=False)
    assert r.status == "completed"
    assert [row["周期"] for row in r.rows] == ["2025 Q2", "2025 Q4"]
    with closing(sqlite3.connect(agent.warehouse)) as db:
        # An independent flat query groups by month, excluding the intervening quarter.
        amounts = db.execute("""
            SELECT substr(o.order_date,1,7), SUM(ROUND(100*o.paid_amount)-ROUND(100*coalesce(r.amount,0)))
            FROM orders o JOIN users u USING(user_id) LEFT JOIN refunds r USING(order_id)
            WHERE o.status='paid' AND u.is_test=0 AND u.region='华东'
              AND substr(o.order_date,1,7) IN ('2025-04','2025-05','2025-06','2025-10','2025-11','2025-12')
            GROUP BY 1 ORDER BY 1
        """).fetchall()
    observed = r.drills[-1].rows
    assert [(row["月份"], round(100 * row["净GMV"])) for row in observed] == amounts
    opening = sum(t[1] for t in amounts[:3])
    closing_cents = sum(t[1] for t in amounts[3:])
    assert r.analysis.bridge.opening_cents == opening
    assert r.analysis.bridge.closing_cents == closing_cents
    assert round(sum(row["净额变化"] for row in r.drills[0].rows) * 100) == closing_cents - opening
    assert all("基期净GMV" in row for row in r.drills[0].rows)
    assert r.analysis.indicators[0].hint.startswith("较基期 · 2025 Q2")
    assert r.analysis.indicators[0].delta == round((closing_cents - opening) * 100 / opening, 2)
    assert "环比" not in r.analysis.summary
    assert r.analysis.premise_note if closing_cents < opening else not r.analysis.premise_note


def test_calendar_dates_do_not_drift_to_previous_sixteen_days(agent):
    q = "2025年11月15号到30号，华东广告净GMV"
    same = agent.ask(q + "对比上月同期", memory=False)
    trailing = agent.ask(q + "环比", memory=False)
    assert same.rows[1] == trailing.rows[1]
    assert same.rows[0]["周期"] == "2025-10-15 至 2025-10-30"
    assert trailing.rows[0]["周期"] == "2025-10-30 至 2025-11-14"
    assert "较上月同期" in same.analysis.summary
    days = [str(date(2025, m, d)) for m in (10, 11) for d in range(15, 31)]
    assert [v["日期"] for v in same.drills[-1].rows] == days
    actual = {row["日期"]: row for row in same.drills[0].rows}
    for index, day in enumerate(days[16:]):
        # Empty groups can be absent in the contribution view, never in the calendar.
        delta = same.drills[-1].rows[index + 16]["净GMV"] - same.drills[-1].rows[index]["净GMV"]
        assert round(delta, 2) == actual.get(day, {}).get("净额变化", 0)


def test_paid_orders_drill_into_counts_with_no_product_fanout(agent):
    q = "2025年11月华东支付订单数与10月环比"
    result = agent.ask(q, memory=False)
    assert result.status == "completed" and result.metric_id == "order_count"
    assert result.analysis.bridge is None
    assert set(result.tables) == {"users", "orders", "refunds"}
    before, current = [row["支付订单数"] for row in result.rows]
    assert result.analysis.indicators[0].delta == round((current - before) * 100 / before, 2)
    assert result.analysis.chart.series == ["支付订单数"] and result.analysis.chart.unit == "单"
    assert [d.title for d in result.drills] == ["渠道贡献", "逐月拆解"]
    segments, trend = result.drills
    assert segments.chart.series == ["订单数变化"] and segments.chart.unit == "单"
    assert sum(row["订单数变化"] for row in segments.rows) == current - before
    assert sum(row["基期支付订单数"] for row in segments.rows) == before
    assert sum(row["本期支付订单数"] for row in segments.rows) == current
    assert [v["支付订单数"] for v in trend.rows] == [before, current]
    assert trend.chart.series == ["支付订单数"]
    assert "退款金额" not in result.analysis.summary and "元" not in segments.insight


@pytest.mark.parametrize(
    "patch",
    [
        {"reference": "2025-10-01"},
        {"reference": Reference("2025-06-01", date(2025, 6, 30))},
        {"reference": Reference(date(2025, 10, 1), date(2025, 10, 2))},
        {"reference": Reference(date(2024, 12, 1), date(2025, 1, 31))},
        {"reference": Reference(date(2025, 11, 1), date(2025, 11, 30))},
        {"reference": None},
        {"comparison": "同比"},
        {"equal_days": 31},
    ],
)
def test_recheck_reference_at_compilation_even_for_constructed_intents(patch):
    intent = ground("2025年12月华东净GMV与10月比较", []).intent
    for compile_plan in (attribution_queries, trend_query):
        with pytest.raises(Clarify):
            compile_plan(replace(intent, **patch))


def test_corresponding_days_preserve_lengths_without_clamping():
    day = date(2024, 2, 1)
    while day < date(2025, 12, 31):
        first = day.replace(day=1)
        previous_last = first - timedelta(days=1)
        if day.day <= previous_last.day:
            previous = previous_last.replace(day=day.day)
            assert Reference(previous, previous).comparison(day, day) == "较上月同期"
        day += timedelta(days=1)
