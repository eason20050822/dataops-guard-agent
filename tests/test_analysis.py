"""Unit tests use numbers independent of the simulation seed."""

from copy import deepcopy
from itertools import repeat

import pytest

from backend.agent.intent import Intent
from backend.analysis import SandboxError, analyze, calculate, describe_drill
from backend.analysis.sandbox import total
from backend.models import Drill


def test_numeric_language_precision_and_undefined_quotients():
    assert calculate("(now - prior) * 100 / prior", now=95.1, prior=100) == -4.9
    assert calculate("1.005") == 1.01
    assert calculate("-1.005") == -1.01
    assert calculate(" -(+a) + b ", a=21.21, b=2.13) == -19.08
    assert calculate("a * (b / 0)", a=0, b=2) is None
    assert calculate("-(0/0)") is None
    assert total([0.005, 0.005]) == 0.01
    assert total(repeat(1.5, 200)) == 300
    with pytest.raises(SandboxError):
        total(repeat(1.5))


@pytest.mark.parametrize(
    "formula",
    [
        "",
        " ",
        "x +",
        "x \n",
        "x # ignore",
        "y",
        "x.value",
        "x()",
        "getattr(x,y)",
        "x.__class__",
        "import os",
        "exec('1')",
        "open(1)",
        "(lambda: 1)()",
        "x if x else 0",
        "True",
        "None",
        "1/0 + x()",
        "[x]",
        "x[0]",
        "{}",
        "(x,)",
        "2**64",
        "4//3",
        "4%3",
        "x=4",
        "x or y",
        "1e309",
        "9" * 190,
        "1+" * 100 + "2",
        "+" * 11 + "3",
        "1+" * 30 + "3",
        "10000000000000*10000000000000",
    ],
)
def test_closed_syntax_and_limits(formula):
    with pytest.raises(SandboxError):
        calculate(formula, x=3)


@pytest.mark.parametrize(
    "value", [None, True, "3", float("nan"), float("-inf"), float("inf"), 10**16]
)
def test_reject_nonfinite_and_nonnumeric_values(value):
    with pytest.raises(SandboxError):
        calculate("x", x=value)


def test_no_object_hooks_or_unbounded_variables():
    class Untrusted(int):
        def __abs__(self):
            raise AssertionError("must not invoke custom operations")

    with pytest.raises(SandboxError):
        calculate("a", a=Untrusted(3))
    with pytest.raises(SandboxError):
        calculate("x", **{f"v{i}": i for i in range(13)})
    with pytest.raises(SandboxError):
        calculate("x", __x=2)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{}],
        [{"退款率": None}],
        [{"内容": "暂无"}],
        [{"类别": "甲", "乱码": 2}],
        [{"实付GMV": 3}, {"实付GMV": 4}],
        [{"周期": "春", "退款率": 1}],
        [{"区域": "东", "退款率": 1}, {"区域": "东", "退款率": 2}],
        [{"月份": 4, "支付订单数": 1}],
        [{"区域": "甲", "退款率": 3}, {"渠道": "乙", "退款率": 4}],
        [{"区域": "甲", "退款率": 3, "订单数": 5}],
        [{"退款率": float("inf")}],
        [{"月份": "2025-02", "净GMV": 35}, {"月份": "2025-01", "净GMV": 60}],
        [{"月份": "2025-01", "净GMV": 35}, {"月份": "2025-13", "净GMV": 60}],
        [{"日期": "2025-01-01", "净GMV": 35}, {"日期": "2025-02-29", "净GMV": 60}],
        [{"区域": str(i), "退款率": i} for i in range(201)],
        [{"区域": "甲", "实付GMV": 10**15}, {"区域": "乙", "实付GMV": 2}],
    ],
)
def test_unknown_or_noncomparable_shapes_fall_back_to_table(rows):
    a = analyze(Intent("net_gmv"), rows, [])
    assert a.chart.type == "table" and not a.indicators
    assert "上升" not in a.summary


def test_remote_projection_and_single_result():
    assert not analyze(None, [{"净GMV": 100}], []).indicators
    a = analyze(Intent("high_value"), [{"高价值客户数": 23}], [])
    assert a.chart.type == "table" and a.indicators[0].value == 23
    assert "23 人" in a.summary


@pytest.mark.parametrize(
    ("dim", "start", "end", "comparison"),
    [
        ("月份", "2024-12", "2025-01", "环比"),
        ("季度", "2024 Q4", "2025 Q1", "环比"),
        ("月份", "2024-07", "2025-07", "同比"),
        ("季度", "2024 Q3", "2025 Q3", "同比"),
        ("日期", "2024-02-29", "2024-03-01", "环比"),
        ("日期", "2024-01-10", "2025-01-10", "同比"),
    ],
)
def test_temporal_alignment_respects_calendar_not_previous_row(dim, start, end, comparison):
    rows = [{dim: start, "净GMV": 120}, {dim: end, "净GMV": 90}]
    a = analyze(Intent("net_gmv", dimension=dim, comparison=comparison), rows, [])
    assert a.chart.type == "line" and a.chart.series == ["净GMV"]
    assert a.indicators[0].delta == -25 and a.indicators[0].delta_unit == "%"
    assert start in a.indicators[0].hint and comparison + "下降" in a.summary


def test_missing_baseline_and_rate_points():
    rows = [{"月份": "2025-03", "次月留存率": 22.31}, {"月份": "2025-04", "次月留存率": 24.38}]
    a = analyze(Intent("retention", dimension="月份", comparison="同比"), rows, [])
    assert a.indicators[0].delta is None and "缺少" in a.caveat
    a = analyze(Intent("retention", dimension="月份"), rows, [])
    assert a.indicators[0].delta == 2.07 and a.indicators[0].delta_unit == "个百分点"
    assert "完整次月" in a.caveat
    rows[1]["月份"] = "2025-05"
    assert analyze(Intent("retention"), rows, []).indicators[0].delta is None


def test_trend_zero_base_tie_and_page_cap():
    values = [{"月份": "2025-01", "商品毛利": 0}, {"月份": "2025-02", "商品毛利": 50}]
    a = analyze(Intent("gross_profit"), values, [])
    assert a.indicators[0].delta is None and "未计算" in a.caveat
    values[0]["商品毛利"] = 50
    assert "持平" in analyze(Intent("gross_profit"), values, []).summary
    rows = [{"月份": f"{2000 + n // 12}-{n % 12 + 1:02}", "商品毛利": n} for n in range(200)]
    assert "200" in analyze(Intent("gross_profit"), rows, []).caveat


def test_composition_requires_positive_additive_complete_categories():
    rows = [{"区域": "南", "净GMV": 25}, {"区域": "北", "净GMV": 75}]
    a = analyze(Intent("net_gmv", dimension="区域"), rows, [])
    assert a.chart.type == "pie" and "75.00%" in a.summary
    assert a.indicators[0].value == 100
    top = analyze(Intent("net_gmv", dimension="区域", limit=2), rows, [])
    assert top.chart.type == "bar" and "部分" in top.caveat
    assert "合计" not in top.summary
    assert analyze(Intent("net_gmv"), rows[:1], []).chart.type == "bar"
    rows[0]["净GMV"] = -50
    assert analyze(Intent("net_gmv"), rows, []).chart.type == "bar"
    rows = [{"渠道": channel, "复购率": 24} for channel in ("新", "老")]
    b = analyze(Intent("repeat_rate"), rows, [])
    assert b.chart.type == "bar" and "简单平均" in b.caveat and "均为" in b.summary
    assert "合计" not in b.summary


def drill(title, rows):
    chart, insight = describe_drill(title, rows)
    return Drill(title=title, rows=rows, chart=chart, sql="SELECT 1", insight=insight)


def test_contributions_handle_offsetting_groups_and_zero_net():
    rows = [{"区域": "甲", "净额变化": 30}, {"区域": "乙", "净额变化": -50}]
    d = drill("区域贡献", rows)
    assert d.chart.type == "bar" and d.chart.series == ["净额变化"]
    assert "250.00%" in d.insight and "抵消" in d.insight and "乙" in d.insight
    rows[1]["净额变化"] = -30
    assert "不计算" in drill("区域贡献", rows).insight
    rows[0]["净额变化"] = rows[1]["净额变化"] = 0
    assert "持平" in drill("区域贡献", rows).insight
    assert "甲渠道" in drill("渠道贡献", [{"渠道": "甲", "净额变化": 30}]).insight


def test_distinct_grains_for_reason_batch_and_monthly_drills():
    reasons = [
        {"退款原因": "甲", "退款金额": 20, "退款额占比": 20},
        {"退款原因": "乙", "退款金额": 80, "退款额占比": 80},
    ]
    d = drill("原因", reasons)
    assert d.chart.type == "pie" and "乙" in d.insight and "80.00%" in d.insight
    assert drill("原因", reasons[:1]).chart.type == "bar"
    batch = [
        {
            "SKU": "SK",
            "批次": "组1",
            "退款金额": 32,
            "退款额占比": 32,
            "退款率": 35,
            "履约延迟率": 3.42,
        }
    ]
    d = drill("商品", batch)
    assert d.chart.type == "table" and "3.42%" in d.insight and "组1" in d.insight
    assert "零" in drill("商品", [{"批次": "一", "退款金额": 0, "退款额占比": None}]).insight
    months = [{"月份": "2025-01", "实付GMV": 60, "净GMV": 34, "退款金额": 26}]
    d = drill("逐月拆解", months)
    assert d.chart.type == "line" and d.chart.series == ["净GMV", "实付GMV", "退款金额"]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"字段": "值"}],
        [{"退款金额": 23, "退款额占比": 7}],
        [{"月份": "2025-01", "净额变化": 10**15}, {"月份": "2025-02", "净额变化": 1}],
        [{"区域": "甲", "净额变化": 1}] * 201,
    ],
)
def test_unavailable_drills(rows):
    assert drill("明细", rows).chart.type == "table"


def cohort():
    return [
        {
            "周期": "2024 Q3",
            "实付GMV": 120,
            "退款金额": 20,
            "净GMV": 100,
            "支付订单数": 10,
            "退款率": 20,
            "履约延迟率": 3,
            "平均配送天数": 2,
        },
        {
            "周期": "2025 Q3",
            "实付GMV": 150,
            "退款金额": 75,
            "净GMV": 75,
            "支付订单数": 15,
            "退款率": 25,
            "履约延迟率": 4,
            "平均配送天数": 2.1,
        },
    ]


@pytest.mark.parametrize(
    ("metric", "name", "delta", "unit"),
    [
        ("net_gmv", "净GMV", -25, "%"),
        ("paid_gmv", "实付GMV", 25, "%"),
        ("refund_rate", "退款率", 5, "个百分点"),
        ("shipping_delay", "履约延迟率", 1, "个百分点"),
        ("avg_delivery", "平均配送天数", 5, "%"),
        ("refund_amount", "退款金额", 275, "%"),
    ],
)
def test_attribution_follows_focus_without_mutating_data(metric, name, delta, unit):
    rows = cohort()
    before = deepcopy(rows)
    drills = [
        drill(
            "批次",
            [
                {
                    "SKU": "TT-77",
                    "批次": "Test1",
                    "退款金额": 15,
                    "退款额占比": 20,
                    "履约延迟率": 3.89,
                }
            ],
        ),
        drill("原因", [{"退款原因": "质量问题", "退款金额": 60, "退款额占比": 80}]),
        drill("空", []),
    ]
    a = analyze(Intent(metric, attribution=True, comparison="同比"), rows, drills)
    assert rows == before and a.chart.series[0] == name and a.chart.type == "bar"
    assert len(a.indicators) == 4 and len(a.actions) == 2
    assert a.indicators[0].delta == delta and a.indicators[0].delta_unit == unit
    assert "同比" in a.summary and "TT-77" in a.summary and "质量问题" in a.summary
    assert "80.00%" in a.summary and "20.00%" in a.summary and "3.89%" in a.summary
    assert "因果" in a.caveat and "不能相加" in a.caveat
    if metric == "net_gmv":
        assert "实付增加 30.00" in a.summary and "退款增加 55.00" in a.summary
        assert "净额减少 25.00" in a.summary
    if metric == "paid_gmv":
        assert "客单价 10.00" in a.summary


def test_unobserved_periods_do_not_imply_rate_zero():
    rows = cohort()
    i = Intent("refund_rate", attribution=True)
    rows[1].update(
        支付订单数=0,
        退款率=None,
        平均配送天数=None,
        履约延迟率=None,
        退款金额=0,
        净GMV=0,
        实付GMV=0,
    )
    a = analyze(i, rows, [])
    assert a.chart.type == "table" and a.indicators[0].delta is None
    assert "缺少" in a.summary and "0.00%" not in a.summary
    rows.reverse()
    a = analyze(i, rows, [])
    assert a.indicators[0].delta is None and "基数" in a.summary
    rows[1]["履约延迟率"] = None
    assert "本期履约延迟率" not in analyze(i, rows, []).summary


def test_attribution_avoids_false_bridge_or_spurious_change():
    i = Intent("net_gmv", attribution=True)
    rows = cohort()
    rows[1]["实付GMV"] = 120
    assert "未对齐" in analyze(i, rows, []).summary
    rows[1].update(净GMV=100, 退款金额=20)
    assert "实付持平" in analyze(i, rows, []).summary
    assert not analyze(i, rows[:1], []).indicators
    for bad in ({"周期": None}, {"周期": "2024 Q3"}, {"支付订单数": "十"}, {"退款率": "异常"}):
        assert not analyze(i, [rows[0], {**rows[1], **bad}], []).indicators


def test_partial_month_and_quarter_warn_without_misleading_deltas():
    rows = [{"月份": "2025-01", "净GMV": 100}, {"月份": "2025-02", "净GMV": 130}]
    i = Intent("net_gmv", start="2025-01-05", end="2025-02-27")
    a = analyze(i, rows, [])
    assert a.indicators[0].delta is None and "不完整" in a.caveat
    rows.append({"月份": "2025-03", "净GMV": 260})
    i = Intent("net_gmv", start="2025-01-05", end="2025-03-31")
    a = analyze(i, rows, [])
    assert a.indicators[0].delta == 100 and "实际覆盖" in a.caveat
    rows = [{"季度": "2025 Q1", "净GMV": 100}, {"季度": "2025 Q2", "净GMV": 130}]
    i = Intent("net_gmv", start="2025-02-01", end="2025-05-31")
    assert analyze(i, rows, []).indicators[0].delta is None


def test_slices_can_be_absent_or_incomplete_without_invented_links():
    i = Intent("net_gmv", attribution=True, channel="广告")
    rows = cohort()
    rows[0]["退款率"] = None
    segment = drill("月份贡献", [{"月份": "2025-08", "净额变化": -25}])
    partial = drill("批次与商品", [{"SKU": "SS", "批次": "B", "退款金额": 15, "退款额占比": 20}])
    invalid = drill("未指定维度", [{"编码": "c", "净额变化": 30}])
    assert invalid.chart.type == "table"
    a = analyze(i, rows, [segment, partial, invalid])
    assert "广告渠道" in a.summary and "延迟率" not in a.summary and "退款率从" not in a.summary
    assert "SS" in a.summary and len(a.actions) == 2
    rows[0]["退款率"] = rows[1]["退款率"]
    assert "退款率从" not in analyze(i, rows, []).summary
