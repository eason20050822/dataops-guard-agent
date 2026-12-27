"""Cutoffs, ranking and time coverage in ordinary metric summaries."""

from datetime import timedelta

import pytest

from backend.agent.grounding import ground
from backend.agent.intent import Intent
from backend.agent.planner import compile_sql
from backend.analysis import analyze
from backend.guardrails import execute_readonly
from backend.warehouse import build_warehouse
from backend.warehouse.generator import END


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    return build_warehouse(tmp_path_factory.mktemp("cutoffs") / "snapshot.sqlite")


def _query(warehouse, question):
    plan = ground(question, [])
    assert plan.intent
    rows = execute_readonly(warehouse, compile_sql(plan.intent, plan.context))
    return rows, analyze(plan.intent, rows, [])


def test_generated_q4_retention_shows_the_observed_value_without_quarterly_change(warehouse):
    rows, result = _query(warehouse, "2025年华东按季度看次月留存率")
    assert rows[-1] == {"季度": "2025 Q4", "次月留存率": 39.8}
    assert result.chart.type == "line"
    assert "39.80%" in result.summary and "2025-11-30" in result.summary
    assert "不完整的季度" in result.caveat and "完整次月" in result.caveat
    assert result.indicators[0].delta is None
    assert "环比" not in result.summary and "最高" not in result.summary
    assert len(result.indicators) == 1 and "不完整" in result.indicators[0].hint


def test_generated_monthly_retention_can_still_compare_october_and_november(warehouse):
    rows, result = _query(warehouse, "2025年华东逐月看次月留存率")
    assert [row["月份"] for row in rows[-2:]] == ["2025-10", "2025-11"]
    assert result.indicators[0].delta == pytest.approx(
        rows[-1]["次月留存率"] - rows[-2]["次月留存率"]
    )
    assert "2025-11-30" in result.summary
    assert "不完整的月份" not in result.caveat


def test_snapshot_day_zero_is_provisional_not_a_final_refund_rate(warehouse):
    rows, result = _query(warehouse, "2025 年 12 月 31 日华东退款率")
    assert rows == [{"退款率": 0}]
    assert "0.00%" in result.summary and str(END) in result.summary
    assert "末期订单仍可能发生退款" in result.caveat


@pytest.mark.parametrize(
    ("metric", "column"),
    [
        ("refund_rate", "退款率"),
        ("refund_amount", "退款金额"),
        ("refund_ratio", "金额退款率"),
        ("refund_orders", "退款单数"),
        ("full_refunds", "全额退款单数"),
        ("full_refund_rate", "全额退款率"),
        ("valid_gmv", "有效GMV"),
        ("valid_aov", "有效客单价"),
        ("valid_orders", "有效订单数"),
        ("net_gmv", "净GMV"),
        ("repeat_rate", "复购率"),
    ],
)
def test_refund_cutoff_is_derived_from_the_maximum_lag_and_applies_to_groups(metric, column):
    rows = [{"区域": region, column: 2} for region in ("华东", "华北")]
    mature = Intent(metric, end=str(END - timedelta(days=9)), dimension="区域")
    censored = Intent(metric, end=str(END - timedelta(days=8)), dimension="区域")
    complete = analyze(mature, rows, [])
    recent = analyze(censored, rows, [])
    assert "末期订单" not in complete.caveat
    assert "末期订单" in recent.caveat and "退款仅计至" in recent.summary
    assert complete.indicators == recent.indicators


def test_settlement_cashflow_has_no_order_lag_warning():
    result = analyze(Intent("refund_amount", settlement=True), [{"退款金额": 12}], [])
    assert "按实际退款日" in result.caveat and "按下单日" not in result.caveat
    assert "退款仅计至" not in result.summary
    gross = analyze(Intent("paid_gmv"), [{"实付GMV": 12}], [])
    assert "退款" not in gross.summary and not gross.caveat


@pytest.mark.parametrize(
    ("metric", "column"), [("avg_delivery", "平均配送天数"), ("shipping_delay", "履约延迟率")]
)
def test_delivery_data_are_simulated_final_durations(metric, column):
    rows = [{column: 6}]
    observed = Intent(metric, end=str(END - timedelta(days=15)))
    due_later = Intent(metric, end=str(END - timedelta(days=14)))
    assert not analyze(observed, rows, []).caveat
    detail = analyze(due_later, rows, []).caveat
    assert "模拟" in detail and str(END) in detail and "可能" in detail


def test_grouped_and_scalar_retention_are_also_limited_to_observable_cohorts():
    for rows in ([{"次月留存率": 42}], [{"区域": "华南", "次月留存率": 42}]):
        annual = analyze(Intent("retention"), rows, [])
        september = analyze(Intent("retention", end="2025-09-30"), rows, [])
        assert "2025-11-30" in annual.summary and "完整次月" in annual.caveat
        assert "2025-11-30" not in september.summary and "完整次月" in september.caveat


@pytest.mark.parametrize(
    ("start", "end", "metric", "column", "delta"),
    [
        ("2024-01-01", "2025-12-31", "paid_gmv", "实付GMV", 25),
        ("2024-01-02", "2025-12-31", "paid_gmv", "实付GMV", None),
        ("2024-01-01", "2025-12-30", "paid_gmv", "实付GMV", None),
        ("2024-01-01", "2025-12-31", "retention", "次月留存率", None),
    ],
)
def test_yearly_comparison_requires_two_complete_calendar_years(start, end, metric, column, delta):
    years = [{"年份": "2024", column: 40}, {"年份": "2025", column: 50}]
    result = analyze(Intent(metric, start=start, end=end, dimension="年份"), years, [])
    assert result.chart.type == "line" and result.indicators[0].delta == delta
    if delta is None:
        assert "不完整的年份" in result.caveat
        assert len(result.indicators) == 1 and "最高" not in result.summary
    else:
        assert "同比上升" in result.summary and "2024" in result.indicators[0].hint


@pytest.mark.parametrize(("ascending", "label", "value"), [(True, "最低", 15), (False, "最高", 39)])
@pytest.mark.parametrize("limit", [1, 2])
def test_ranked_periods_select_the_requested_extreme_and_do_not_form_a_trend(
    ascending, label, value, limit
):
    rows = [{"月份": "2025-12", "退款率": 15}, {"月份": "2025-10", "退款率": 39}]
    ranked = rows if ascending else rows[::-1]
    intent = Intent("refund_rate", dimension="月份", ascending=ascending, limit=limit)
    result = analyze(intent, ranked[:limit], [])
    assert result.chart.type == "bar" and label in result.summary
    assert result.indicators[0].value == value
    assert result.indicators[0].hint == ranked[0]["月份"]
    assert all(item.delta is None for item in result.indicators)
    assert "环比" not in result.summary and "同比" not in result.summary


def test_partial_rank_of_a_cohort_is_identified():
    result = analyze(
        Intent("retention", dimension="季度", limit=1),
        [{"季度": "2025 Q4", "次月留存率": 41}],
        [],
    )
    assert "不完整的季度" in result.caveat and "2025-11-30" in result.summary


def test_one_partial_period_has_an_explicit_coverage_warning():
    result = analyze(
        Intent("paid_gmv", dimension="月份", start="2025-10-02", end="2025-10-09"),
        [{"月份": "2025-10", "实付GMV": 80}],
        [],
    )
    assert "部分时段" in result.summary and "覆盖不完整" in result.caveat
    assert "同比" not in result.summary and "最高" not in result.summary


def test_an_incomplete_first_month_cannot_be_the_highest_complete_month():
    rows = [
        {"月份": "2025-01", "实付GMV": 150},
        {"月份": "2025-02", "实付GMV": 40},
        {"月份": "2025-03", "实付GMV": 80},
    ]
    result = analyze(
        Intent("paid_gmv", dimension="月份", start="2025-01-20", end="2025-03-31"),
        rows,
        [],
    )
    assert result.indicators[0].delta == 100
    assert result.indicators[1].label == "完整期最高"
    assert result.indicators[1].value == 80
    assert "实际覆盖" in result.caveat


@pytest.mark.parametrize(
    ("dimension", "label"),
    [("日期", "20250103"), ("日期", "2025-W01-3"), ("月份", "2025-13"), ("年份", "25")],
)
def test_ranked_periods_require_calendar_labels_even_with_one_row(dimension, label):
    result = analyze(
        Intent("paid_gmv", dimension=dimension, limit=1),
        [{dimension: label, "实付GMV": 20}],
        [],
    )
    assert result.chart.type == "table" and not result.indicators
