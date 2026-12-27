"""Crosstabs are independently grouped, with no rate averaging or manufactured zeroes."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

import pytest

from backend.agent.attribution import attribution_queries
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.agent.planner import compile_sql
from backend.agent.segment_series import Series
from backend.analysis import analyze
from backend.config import Settings
from backend.eval import field_regression as field
from backend.llm import LLMClient
from backend.warehouse import build_warehouse

Q = "2025年华东和华南按月看退款率"


@pytest.fixture(scope="module", params=[42, 73])
def agent(tmp_path_factory, request):
    settings = Settings(tmp_path_factory.mktemp("parallel-series"))
    build_warehouse(settings.warehouse, seed=request.param)
    return Agent(settings, LLMClient(mode="local"))


def test_each_cell_uses_its_own_denominator_and_independent_region(agent):
    r = agent.ask(Q, memory=False)
    assert r.status == "completed" and len(r.rows) == 12
    assert (
        r.analysis.chart.series == ["华东退款率", "华南退款率"] and r.analysis.chart.type == "line"
    )
    assert r.analysis.chart.unit == "%" and r.analysis.chart.x == "月份"
    assert "独立计算分母" in ground(Q, []).prompt
    groups = defaultdict(list)
    with closing(sqlite3.connect(agent.warehouse)) as db:
        records = db.execute("""
            SELECT o.order_date,u.region,r.amount FROM orders o
            JOIN users u USING(user_id) LEFT JOIN refunds r USING(order_id)
            WHERE o.status='paid' AND u.is_test=0 AND o.order_date LIKE '2025-%'
        """)
        for day, region, amount in records:
            groups[day[:7], region].append(int(bool(amount)))
    expected = []
    for m in range(1, 13):
        month = f"2025-{m:02}"
        row = {"月份": month}
        for region in ("华东", "华南"):
            facts = groups[month, region]
            rate = Decimal(100 * sum(facts)) / len(facts)
            row[region + "退款率"] = float(rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        expected.append(row)
    assert expected == r.rows
    gaps = [round(abs(x["华东退款率"] - x["华南退款率"]), 2) for x in expected]
    assert [x.value for x in r.analysis.indicators[-2:]] == [gaps[-1], max(gaps)]
    assert all(x.unit == "个百分点" for x in r.analysis.indicators[-2:])
    assert "分母" in r.analysis.caveat and "百分点" in r.analysis.summary
    assert (
        field.judge(
            57, r.status, field.normalize(57, r), field.reference_results(agent.warehouse)[57]
        )
        == "matched"
    )


@pytest.mark.parametrize(
    ("query", "members", "measure"),
    [
        ("2025年广告和自然渠道按季度看净GMV", ("广告", "自然"), "净GMV"),
        ("2025年华东广告和推荐渠道按月看支付订单数", ("广告", "推荐"), "支付订单数"),
        ("2025年华南、华北和华东按月看转化率", ("华南", "华北", "华东"), "转化率"),
        ("2025年华南和华北按月看广告渠道的退款率", ("华南", "华北"), "退款率"),
        ("2025年华南与华北按季度看有效GMV", ("华南", "华北"), "有效GMV"),
        ("2025年华东与华北按月看退款率，按金额计算", ("华东", "华北"), "金额退款率"),
        ("2025年华北和西部按月看新注册用户数", ("华北", "西部"), "新增用户数"),
        ("2025年6月和8月按月看华东和华南客单价", ("华东", "华南"), "客单价"),
    ],
)
def test_crosstab_preserves_each_separate_query(agent, query, members, measure):
    run = agent.ask(query, memory=False)
    assert run.status == "completed" and not run.truncated
    assert run.analysis.chart.series == [v + measure for v in members]
    series = ground(query, []).intent.series
    assert series.members == members
    for member in members:
        # Form the narrower question without reusing the compiler's pivot.
        names = next(
            s for s in ("和".join(members), "与".join(members), "华南、华北和华东") if s in query
        )
        short = agent.ask(query.replace(names, member), memory=False)
        assert short.status == "completed"
        assert [(row[run.dimension], row[member + measure]) for row in run.rows] == [
            (row[short.dimension], row[measure]) for row in short.rows
        ]


def test_nulls_and_partial_boundaries_do_not_turn_into_winners_or_a_trend():
    i = ground("2025年1月15日至3月10日华东和华南按月看退款率", []).intent
    rows = [
        {"月份": "2025-01", "华东退款率": 100, "华南退款率": 0},
        {"月份": "2025-02", "华东退款率": 2, "华南退款率": 4},
        {"月份": "2025-03", "华东退款率": 3, "华南退款率": None},
    ]
    a = analyze(i, rows, [])
    assert len(a.indicators) == 2
    assert all(card.delta is None for card in a.indicators)
    assert a.indicators[1].value is None
    assert "暂无记录" in a.summary and "部分时段" in a.summary
    assert "差距最大" not in a.summary


def test_disjoint_months_do_not_imply_an_adjacent_reference_and_ties_are_explicit():
    i = ground(Q, []).intent
    rows = [{"月份": m, "华东退款率": 2, "华南退款率": 3} for m in ("2025-01", "2025-03")]
    a = analyze(i, rows, [])
    assert a.indicators[0].delta is None and "并列" in a.indicators[-1].hint
    assert "差距最大" not in a.summary


@pytest.mark.parametrize(
    "bad",
    [
        {"月份": "2025-03", "华南退款率": 1, "华东退款率": 2},
        {"月份": "2025-03", "华东退款率": "invalid", "华南退款率": 2},
        {"月份": "2025-03", "华东退款率": 1, "华北退款率": 2},
        {"月份": "2025-13", "华东退款率": 1, "华南退款率": 2},
        {"月份": "2025-02", "华东退款率": 1, "华南退款率": 2},
    ],
)
def test_unrecognized_shape_duplicate_or_inconsistent_dates_use_plain_table(bad):
    i = ground(Q, []).intent
    a = analyze(i, [{"月份": "2025-02", "华东退款率": 1, "华南退款率": 2}, bad], [])
    assert a.chart.type == "table" and not a.indicators


@pytest.mark.parametrize(
    "q",
    [
        "2025年华东、华南订单量对比",
        "2025年华东和华南按月合计订单数",
        "2025年华东广告和华南社交按月看净GMV",
        "2025年华东和华南按月看复购率",
        "2025年华东广告和华南按月看净GMV",
        "2025年华东和华南按月看净GMV同比",
        "2025年华东与华南按月净GMV下滑归因",
        "2025年华东和华南各渠道退款率",
        "2025年华东和华南各月退款金额前3",
    ],
)
def test_ambiguous_member_specific_qualifiers_and_unsupported_aggregates(q):
    with pytest.raises(Clarify):
        g = ground(q, [])
        compile_sql(g.intent, g.context)


@pytest.mark.parametrize(
    "broken",
    [
        Series("国家", ("华东", "华南")),
        Series("区域", ("华东", "华东")),
        Series("渠道", ("广告",)),
        Series("区域", ("华东", "未知")),
        Series("区域", ("华南", "自然")),
        Series("区域", ["华南", "华东"]),
        Series("区域", ("华东", True)),
    ],
)
def test_hand_constructed_members_are_checked_in_compiler_and_attribution(broken):
    g = ground(Q, [])
    invalid = replace(g.intent, series=broken)
    with pytest.raises(Clarify):
        compile_sql(invalid, g.context)
    with pytest.raises(Clarify):
        attribution_queries(replace(invalid, attribution=True))
