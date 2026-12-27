"""Rolling comparisons must preserve calendar coverage, evidence and real direction."""

import sqlite3
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

import pytest

from backend.agent.attribution import attribution_queries, trend_query
from backend.agent.engine import Agent
from backend.agent.intent import Intent, parse_intent
from backend.analysis import analyze, describe_drill
from backend.config import Settings
from backend.guardrails import execute_readonly, guard_sql
from backend.llm import LLMClient
from backend.warehouse.generator import END, MAX_REFUND_LAG_DAYS


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("rolling-attr")), LLMClient(mode="local"))


def _assert_totals(group, period):
    for key in ["净GMV", "退款金额", "实付GMV", "支付订单数"]:
        assert sum(Decimal(str(r[key])) for r in group) == Decimal(str(period[key])), key


@pytest.mark.parametrize(
    ("first", "last", "comparison", "prior_first", "prior_last"),
    [
        ("2025-12-25", "2025-12-31", "环比", "2025-12-18", "2025-12-24"),
        ("2025-12-02", "2025-12-31", "环比", "2025-11-02", "2025-12-01"),
        ("2025-10-03", "2025-12-31", "环比", "2025-07-05", "2025-10-02"),
        ("2025-09-30", "2025-12-30", "环比", "2025-06-30", "2025-09-29"),
        ("2025-01-01", "2025-01-01", "环比", "2024-12-31", "2024-12-31"),
        ("2025-02-20", "2025-03-03", "同比", "2024-02-20", "2024-03-03"),
        ("2025-06-01", "2025-06-07", "同比", "2024-06-01", "2024-06-07"),
    ],
)
def test_daily_windows_reconstruct_their_own_receipts(
    agent, first, last, comparison, prior_first, prior_last
):
    intent = Intent(
        "net_gmv",
        start=first,
        end=last,
        attribution=True,
        comparison=comparison,
        region="西部",
        channel="社交",
    )
    title, sql = trend_query(intent)
    daily = execute_readonly(agent.warehouse, guard_sql(sql))
    assert title == "逐日拆解" and 2 <= len(daily) <= 184
    main, part, *_ = attribution_queries(intent)
    prior, current = execute_readonly(agent.warehouse, guard_sql(main[1]))
    assert [r["日期"] for r in daily] == sorted({r["日期"] for r in daily})
    for start, end, summary in [(prior_first, prior_last, prior), (first, last, current)]:
        selected = [r for r in daily if start <= r["日期"] <= end]
        assert len(selected) == (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        _assert_totals(selected, summary)
    for row in daily:
        if row["支付订单数"] == 0:
            assert row["履约延迟率"] is None and row["退款率"] is None and row["净GMV"] == 0
    if part[0] == "日期贡献":
        values = execute_readonly(agent.warehouse, guard_sql(part[1]))
        assert all(first <= r["日期"] <= last for r in values)
        assert sum(Decimal(str(r["净额变化"])) for r in values) == (
            Decimal(str(current["净GMV"])) - Decimal(str(prior["净GMV"]))
        )


def test_long_rolling_window_preserves_both_sides_of_one_boundary_month(agent):
    run = agent.ask("最近180天华东净GMV环比表现", memory=False)
    assert run.status == "completed"
    drill = run.drills[-1]
    assert (
        drill.title == "逐月拆解" and "不完整月份" in drill.insight and "最高" not in drill.insight
    )
    assert [r["月份"] for r in drill.rows[6:8]] == [
        "2025-07-01 至 2025-07-04",
        "2025-07-05 至 2025-07-31",
    ]
    _assert_totals(drill.rows[:7], run.rows[0])
    _assert_totals(drill.rows[7:], run.rows[1])


def test_approval_keeps_the_same_daily_plan_and_corrects_a_false_premise(agent):
    plan = agent.ask("最近 7 天华东净 GMV 为什么下滑？", memory=False, confirm=True)
    assert plan.status == "pending" and not plan.rows and not plan.analysis.premise_note
    assert plan.drills[-1].title == "逐日拆解"
    run = agent.confirm(plan.id)
    assert [d.sql for d in plan.drills] == [d.sql for d in run.drills]
    assert run.status == "completed" and run.analysis.indicators[0].delta == 58.60
    assert "上升" in run.analysis.premise_note and "下降" in run.analysis.premise_note
    assert "不足 11 天" in run.analysis.actions[0]
    assert [r["净GMV"] for r in run.rows] == [24952.2, 39573.1]
    assert len(run.drills[-1].rows) == 14
    _assert_totals(run.drills[-1].rows[:7], run.rows[0])
    _assert_totals(run.drills[-1].rows[7:], run.rows[1])
    assert run.drills[-1].chart.x == "日期"


@pytest.mark.parametrize(
    "values,expected",
    [
        ([1], "无法比较"),
        ([0, 0], "均为"),
        ([3, 2, 3], "并列最高"),
        ([1, 2], "2025-12-02"),
    ],
)
def test_peak_words_require_evidence(values, expected):
    rows = [
        {"日期": f"2025-12-{n:02}", "实付GMV": v, "净GMV": v, "退款金额": 0}
        for n, v in enumerate(values, 1)
    ]
    chart, text = describe_drill("逐日拆解", rows)
    assert chart.x == "日期" and chart.type == "line" and expected in text
    if len(set(values)) == 1:
        assert "最高" not in text


@pytest.mark.parametrize(
    ("part", "expected"),
    [
        ("为什么下滑", "下降"),
        ("为何走低", "下降"),
        ("为什么增长", "上升"),
        ("环比为何飙升", "上升"),
        ("环比是否下降", ""),
        ("为什么没有下降", ""),
        ("环比增加了吗", ""),
        ("环比涨跌如何", ""),
        ("为什么先下降再上升", ""),
        ("如果下降会怎样", ""),
    ],
)
def test_direction_excludes_mixed_or_open_questions(part, expected):
    i = parse_intent("2025 Q4 华东净GMV" + part)
    assert i.asserted_direction == expected


def test_direction_requires_a_valid_difference():
    i = Intent("net_gmv", attribution=True, comparison="环比", asserted_direction="上升")

    def total(label, value):
        return {"周期": label, "支付订单数": 1, "退款金额": 0, "实付GMV": value, "净GMV": value}

    for before, after in [(0, 5), (0, 0), (3, 5)]:
        assert not analyze(i, [total("甲", before), total("乙", after)], []).premise_note
    assert "持平" in analyze(i, [total("甲", 5), total("乙", 5)], []).premise_note


def test_refund_window_has_the_same_bound_as_the_synthetic_source(agent):
    with closing(sqlite3.connect(f"{agent.warehouse.as_uri()}?mode=ro", uri=True)) as db:
        days = db.execute("""
            SELECT MAX(julianday(r.refund_date)-julianday(o.order_date))
            FROM orders o JOIN refunds r USING(order_id)
        """).fetchone()[0]
    assert 0 < days <= MAX_REFUND_LAG_DAYS == 11
    for age in (10, 11, 12):
        start = (END - timedelta(days=age)).isoformat()
        i = Intent(
            "refund_rate", start=start, end=END.isoformat(), attribution=True, comparison="环比"
        )
        _, sql = attribution_queries(i)[0]
        result = analyze(i, execute_readonly(agent.warehouse, guard_sql(sql)), [])
        assert any("不足 11 天" in a for a in result.actions) == (age < MAX_REFUND_LAG_DAYS)


@pytest.mark.parametrize(
    ("q", "key", "field"),
    [
        ("退款原因是什么", "refund_orders", "原因"),
        ("退款原因有哪些", "refund_orders", "原因"),
        ("退货原因分布", "refund_orders", "原因"),
        ("退款理由是哪几种", "refund_orders", "原因"),
        ("工单类型是什么", "ticket_count", "工单类型"),
        ("工单类别有哪些", "ticket_count", "工单类型"),
        ("工单分类是哪些", "ticket_count", "工单类型"),
        ("各退款原因的退款金额", "refund_amount", "原因"),
    ],
)
def test_categorical_questions_are_distributions(agent, q, key, field):
    answer = agent.ask("2025年12月华东" + q, memory=False)
    assert answer.status == "completed", answer.message
    assert answer.metric_id == key and len(answer.rows) > 1
    assert all(r[field] for r in answer.rows)


@pytest.mark.parametrize(
    "q",
    [
        "工单类型是账号注销的工单量",
        "工单类别为其他的工单数",
        "退款原因是无货的退款金额",
        "退款原因为缺货的退款单数",
        "退货原因=不想要的退款单数",
        "退款理由是贵的退款额",
    ],
)
def test_unknown_filters_do_not_silently_become_a_distribution(agent, q):
    answer = agent.ask("2025年12月华东" + q, memory=False)
    assert answer.status == "clarify" and not answer.rows and not answer.sql
