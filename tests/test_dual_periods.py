"""One question, two distinct time keys. Validate periods as well as the numbers."""

from dataclasses import replace

import pytest

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.agent.planner import compile_sql
from backend.analysis import analyze
from backend.config import Settings
from backend.eval import field_regression
from backend.llm import LLMClient
from backend.models import Run
from backend.warehouse import build_warehouse

QUESTION = "2025年11月华南净GMV同比和环比变化分别是多少？"


@pytest.fixture(scope="module", params=[42, 73])
def agent(tmp_path_factory, request):
    settings = Settings(tmp_path_factory.mktemp("two-references"))
    build_warehouse(settings.warehouse, seed=request.param)
    return Agent(settings, LLMClient(mode="local"))


def test_three_amounts_and_both_deltas_are_checked_with_reference_facts(agent):
    r = agent.ask(QUESTION, memory=False)
    assert r.status == "completed" and not r.drills and len(r.rows) == 1
    assert r.sql.count("LEFT JOIN indexed_periods") == 2
    assert r.analysis.chart.series == ["净GMV", "同期净GMV", "上期净GMV"]
    assert r.analysis.chart.unit == "元" and r.analysis.chart.type == "bar"
    assert [x.label for x in r.analysis.indicators] == ["净GMV", "同比变化", "环比变化"]
    expected = field_regression.reference_results(agent.warehouse)[52]
    assert field_regression.normalize(52, r) == expected
    assert [card.value for card in r.analysis.indicators] == [expected[0][v] for v in (1, 2, 4)]
    assert "2024-11" in r.analysis.summary and "2025-10" in r.analysis.summary
    assert {"mom", "yoy"}.issubset({hit.id for hit in r.metrics})
    assert all(hit.id != "attribution" for hit in r.metrics)


@pytest.mark.parametrize(
    ("q", "target", "key"),
    [
        ("2025年Q4华东订单退款率", "2025 Q4", "退款率"),
        ("2025年1月的支付订单数", "2025-01", "支付订单数"),
        ("2025年11月华南净GMV", "2025-11", "净GMV"),
        ("2025年3月华北退款金额", "2025-03", "退款金额"),
    ],
)
def test_single_month_or_quarter_has_the_same_values_as_both_separate_analyses(
    agent, q, target, key
):
    r = agent.ask(q + "环比和同比", memory=False)
    assert r.status == "completed" and len(r.rows) == 1
    row = r.rows[0]
    assert row[r.dimension] == target
    for how, prefix in (("同比", "同期"), ("环比", "上期")):
        compared = agent.ask(q + how, memory=False)
        assert row[how + "基期"] == compared.rows[0]["周期"]
        assert row[key] == compared.rows[1][key]
        assert row[prefix + key] == compared.rows[0][key]
        suffix = "变化(百分点)" if key.endswith("率") else "变化率"
        assert row[how + suffix] == compared.analysis.indicators[0].delta


def test_early_calendar_has_no_prior_year_but_a_valid_previous_month(agent):
    r = agent.ask("2024年3月华北实付GMV环比和同比", memory=False)
    row = r.rows[0]
    assert row["同比基期"] is row["同期实付GMV"] is row["同比变化率"] is None
    assert row["环比基期"] == "2024-02" and isinstance(row["环比变化率"], float)
    assert r.analysis.chart.series == ["实付GMV", "上期实付GMV"]
    assert r.analysis.indicators[1].value is None and r.analysis.indicators[2].value is not None


def test_each_month_keeps_its_two_calendar_neighbors(agent):
    question = "2025年华东按月的有效GMV"
    dual = agent.ask(question + "同比与环比", memory=False)
    assert dual.status == "completed" and len(dual.rows) == 12
    for how, prefix in (("同比", "同期"), ("环比", "上期")):
        single = agent.ask(question + how, memory=False)
        for both, one in zip(dual.rows, single.rows, strict=True):
            assert one["月份"] == both["月份"]
            assert one["基期"] == both[how + "基期"]
            for name in ("有效GMV", prefix + "有效GMV", how + "变化率"):
                assert one[name] == both[name]


def test_last_retention_quarter_does_not_compare_to_two_complete_quarters(agent):
    r = agent.ask("2025年按季度看次月留存率同比及环比", memory=False)
    assert len(r.rows) == 4 and r.analysis.chart.type == "line"
    assert all(v is None for v in list(r.rows[-1].values())[2:])
    assert r.analysis.indicators[1].value is r.analysis.indicators[2].value is None
    assert "部分时段" in r.analysis.summary


@pytest.mark.parametrize(
    "question",
    [
        "同比及环比净GMV",
        "2025年净GMV同比和环比",
        "2025年Q4净GMV同比或环比",
        "2025年11月1日至15日净GMV同比和环比",
        "2025年Q3华东退款率同比和环比为什么下滑",
        "2025年按年支付订单数同比和环比",
        "2025年Q4华东和华南按月净GMV同比和环比",
        "2025年按月看退款金额同比与环比最高的前三",
        "2025年11月按渠道看净GMV同比和环比",
        "2025年11月净GMV同比环比同比",
        "2025年11月华东净GMV与9月比较同比及环比",
    ],
)
def test_mixed_grain_or_ambiguous_request_asks_for_clarification(question):
    with pytest.raises(Clarify):
        g = ground(question, [])
        compile_sql(g.intent, g.context)


def test_year_cannot_be_its_own_second_reference_dimension():
    g = ground(QUESTION, [])
    with pytest.raises(Clarify):
        compile_sql(replace(g.intent, dimension="年份"), g.context)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("同比基期", "2024-12"),
        ("环比基期", "2025-09"),
        ("月份", "2025-10"),
        ("上期净GMV", 99),
        ("同期净GMV", 100),
        ("同比变化率", 0),
        ("环比变化率", 0),
        ("同比基期", None),
        ("环比基期", None),
    ],
)
def test_tampered_reference_dates_or_values_suppress_generated_conclusions(key, value):
    row = {
        "月份": "2025-11",
        "净GMV": 110,
        "同比基期": "2024-11",
        "同期净GMV": 200,
        "同比变化率": -45,
        "环比基期": "2025-10",
        "上期净GMV": 100,
        "环比变化率": 10,
    }
    intent = ground(QUESTION, []).intent
    assert analyze(intent, [row], []).chart.type == "bar"
    bad = {**row, key: value}
    assert analyze(intent, [bad], []).chart.type == "table"
    result = Run(id="test", question=QUESTION, mode="local", model="test", rows=[bad])
    assert (
        field_regression.judge(
            52, "completed", field_regression.normalize(52, result), [[200, 110, -45, 100, 10]]
        )
        == "mismatch"
    )
