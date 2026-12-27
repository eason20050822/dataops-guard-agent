"""Calendar-aligned comparisons must preserve date scope, rate units and null baselines."""

from dataclasses import replace

import pytest

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import SUPPORTED_METRICS, Clarify, Intent
from backend.agent.planner import compile_sql
from backend.analysis import analyze
from backend.analysis.measures import UNITS
from backend.config import Settings
from backend.guardrails import execute_readonly
from backend.llm import LLMClient
from backend.semantic_layer.catalog import by_id


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("aligned")), LLMClient(mode="local"))


def test_approval_includes_historical_read_but_only_projects_requested_months(agent):
    planned = agent.ask("2025年华东按月净GMV同比", memory=False, confirm=True)
    assert planned.status == "pending" and not planned.rows and not planned.drills
    assert "2024-01-01" in planned.sql and "2025-12-31" in planned.sql
    completed = agent.confirm(planned.id)
    assert completed.sql == planned.sql
    assert [row["月份"] for row in completed.rows] == [f"2025-{m:02}" for m in range(1, 13)]
    assert [row["基期"] for row in completed.rows] == [f"2024-{m:02}" for m in range(1, 13)]
    assert completed.rows[-1] == {
        "月份": "2025-12",
        "净GMV": 137222.79,
        "基期": "2024-12",
        "同期净GMV": 166094.54,
        "同比变化率": -17.38,
    }
    assert completed.analysis.chart.series == ["净GMV", "同期净GMV"]
    assert completed.analysis.indicators[0].delta == -17.38
    assert "2024-12" in completed.analysis.indicators[0].hint
    assert "17.38%" in completed.analysis.summary


@pytest.mark.parametrize("metric", sorted(SUPPORTED_METRICS - {"high_value"}))
def test_aligned_quarters_match_two_independent_single_year_queries(agent, metric):
    data = ground(f"2025 年按季度看{by_id(metric).title}同比", [])
    i = data.intent
    assert i.metric == metric and i.comparison == "同比" and i.dimension == "季度"
    now = replace(i, comparison="")
    prior = replace(now, start="2024-01-01", end="2024-12-31")

    def run(intent):
        return execute_readonly(agent.warehouse, compile_sql(intent, data.context))

    current, reference, paired = run(now), run(prior), run(i)
    assert len(current) == len(reference) == len(paired) == 4
    name = list(current[0])[1]
    points = UNITS[name] == "%"
    delta_key = "同比变化(百分点)" if points else "同比变化率"
    for row, actual, old in zip(paired, current, reference, strict=True):
        assert row["季度"] == actual["季度"]
        assert row[name] == actual[name]
        if metric == "retention" and row["季度"] == "2025 Q4":
            assert row["基期"] is row["同期" + name] is row[delta_key] is None
            continue
        assert old["季度"] == row["基期"]
        assert old[name] == row["同期" + name]
        delta = actual[name] - old[name]
        expected = delta if points else 100 * delta / old[name]
        assert row[delta_key] == pytest.approx(expected, abs=0.00501)
    result = analyze(i, paired, [])
    assert result.chart.type == "line"
    assert result.chart.series == [name, "同期" + name]
    assert result.indicators[0].unit == UNITS[name]


def test_two_years_missing_pre_snapshot_baselines_are_not_filled(agent):
    result = agent.ask("2024年到2025年按季度看订单数同比", memory=False)
    assert len(result.rows) == 8
    assert all(row["基期"] is None and row["同比变化率"] is None for row in result.rows[:4])
    assert result.rows[4]["基期"] == "2024 Q1"
    assert "4 期" in result.analysis.caveat
    first = agent.ask("2024年按月看华东净GMV同比", memory=False)
    assert first.analysis.chart.series == ["净GMV"]
    assert first.analysis.indicators[0].delta is None


@pytest.mark.parametrize(
    ("question", "key", "prior", "label"),
    [
        ("2025年按月看复购率环比", "月份", "2024-12", "上期复购率"),
        ("2025年按季度看广告投放费用环比", "季度", "2024 Q4", "上期活动支出"),
        ("2025年按年份看华东净GMV同比", "年份", "2024", "同期净GMV"),
        ("2025年按季度看履约延迟率同比", "季度", "2024 Q1", "同期履约延迟率"),
    ],
)
def test_boundary_pairs_do_not_accidentally_read_the_previous_returned_row(
    agent, question, key, prior, label
):
    result = agent.ask(question, memory=False)
    assert result.status == "completed", result.message
    assert result.rows[0][key].startswith("2025")
    assert result.rows[0]["基期"] == prior
    assert label in result.analysis.chart.series


@pytest.mark.parametrize(
    "question",
    [
        "2025年1月3日到2025年2月3日按月看净GMV同比",
        "2025年按月订单数同比最高的前3个月",
        "2025年按季度看高价值客户数同比",
    ],
)
def test_partial_ranked_or_non_period_metrics_require_clarification(agent, question):
    result = agent.ask(question, memory=False)
    assert result.status == "clarify"
    assert not result.rows


def test_calendar_gap_preserves_prior_without_treating_a_zero_as_absent():
    intent = Intent("net_gmv", dimension="月份", comparison="环比")
    rows = [
        {"月份": "2025-01", "净GMV": 80, "基期": "2024-12", "上期净GMV": 40, "环比变化率": 100},
        {"月份": "2025-03", "净GMV": 90, "基期": None, "上期净GMV": None, "环比变化率": None},
        {"月份": "2025-04", "净GMV": 0, "基期": "2025-03", "上期净GMV": 90, "环比变化率": -100},
        {"月份": "2025-05", "净GMV": 120, "基期": "2025-04", "上期净GMV": 0, "环比变化率": None},
    ]
    a = analyze(intent, rows, [])
    assert a.chart.series == ["净GMV", "上期净GMV"]
    assert a.indicators[0].delta is None
    assert "非正" in a.indicators[0].hint
    assert "1 期" in a.caveat


@pytest.mark.parametrize(
    "modified",
    [
        {"月份": "not-a-date"},
        {"月份": "2025-13"},
        {"基期": "2024-01"},
        {"基期": None},
        {"上期净GMV": None},
        {"上期净GMV": 0},
        {"环比变化率": -99},
        {"环比变化率": "50%"},
        {"额外列": 8},
        {"净GMV": "未标明数值"},
    ],
)
def test_inconsistent_remote_or_corrected_rows_fall_back_to_table(modified):
    intent = Intent("net_gmv", dimension="月份", comparison="环比")
    row = {"月份": "2025-01", "净GMV": 80, "基期": "2024-12", "上期净GMV": 40, "环比变化率": 100}
    result = analyze(intent, [{**row, **modified}], [])
    assert result.chart.type == "table"
    assert not result.indicators


def test_unknown_comparison_modes_cannot_become_identifiers():
    plan = ground("2025年按月净GMV同比", [])
    for field in ("comparison", "metric", "dimension"):
        with pytest.raises(Clarify):
            compile_sql(replace(plan.intent, **{field: "unrecognized"}), plan.context)
