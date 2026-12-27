"""Calendar contracts use the warehouse snapshot, independent of the system date."""

import calendar
from datetime import date, timedelta

import pytest

from backend.agent.calendar_window import WindowError, parse_window


@pytest.mark.parametrize(
    "question, expected",
    [
        ("订单数", ("2025-01-01", "2025-12-31", "2025 年")),
        ("去年上半年", ("2024-01-01", "2024-06-30", "2024 年上半年")),
        ("去年第四季度", ("2024-10-01", "2024-12-31", "2024 Q4")),
        ("二零二五年一月", ("2025-01-01", "2025-01-31", "2025 年 1 月")),
        ("今年二月", ("2025-02-01", "2025-02-28", "2025 年 2 月")),
        ("二〇二四年二月二十九号", ("2024-02-29", "2024-02-29", "2024-02-29")),
        ("2024年2月29", ("2024-02-29", "2024-02-29", "2024-02-29")),
        ("2024与2025", ("2024-01-01", "2025-12-31", "2024 至 2025 年")),
        ("近两年", ("2024-01-01", "2025-12-31", "2024 至 2025 年")),
        ("2025年1-3月", ("2025-01-01", "2025-03-31", "2025-01-01 至 2025-03-31")),
    ],
)
def test_period_labels(question, expected):
    assert parse_window(question, "order_count") == expected


@pytest.mark.parametrize(
    "question, start, end",
    [
        ("2024/2/29", "2024-02-29", "2024-02-29"),
        ("24年二月二十九", "2024-02-29", "2024-02-29"),
        ("2024年二月最后一天", "2024-02-29", "2024-02-29"),
        ("2025年十月上旬", "2025-10-01", "2025-10-10"),
        ("上个月第一天", "2025-11-01", "2025-11-01"),
        ("1月3日", "2025-01-03", "2025-01-03"),
        ("2024年10月1日至12月31日", "2024-10-01", "2024-12-31"),
        ("2024.10.01起至2024.12.31", "2024-10-01", "2024-12-31"),
        ("2024年2月28日到29日", "2024-02-28", "2024-02-29"),
        ("2025年10月1-3日", "2025-10-01", "2025-10-03"),
        ("2024-12-31至2025-01-01", "2024-12-31", "2025-01-01"),
        ("2024-02-28~03-01", "2024-02-28", "2024-03-01"),
        ("2025年10月到12月", "2025-10-01", "2025-12-31"),
        ("2025年一月份至二月份", "2025-01-01", "2025-02-28"),
        ("2024年12月底至2025年二月初", "2024-12-31", "2025-02-01"),
        ("2025年前三个月", "2025-01-01", "2025-03-31"),
        ("2025年前三季度", "2025-01-01", "2025-09-30"),
        ("2024年十二月至2025年二月", "2024-12-01", "2025-02-28"),
        ("2024-12至2025-02", "2024-12-01", "2025-02-28"),
        ("2025年一到三月", "2025-01-01", "2025-03-31"),
        ("2025年一至三季度", "2025-01-01", "2025-09-30"),
        ("2025Q1-Q3", "2025-01-01", "2025-09-30"),
        ("2025Q4环比Q3", "2025-10-01", "2025-12-31"),
        ("2024Q4至2025Q1", "2024-10-01", "2025-03-31"),
        ("2024年下半年到2025年上半年", "2024-07-01", "2025-06-30"),
        ("截至2024年二月底", "2024-01-01", "2024-02-29"),
        ("截止2025年三季度末", "2025-01-01", "2025-09-30"),
        ("截至2025-10-31", "2025-01-01", "2025-10-31"),
        ("2024年12月至今", "2024-12-01", "2025-12-31"),
        ("今年年初至今", "2025-01-01", "2025-12-31"),
    ],
)
def test_calendar_periods_and_inherited_units(question, start, end):
    assert parse_window(question, "order_count")[:2] == (start, end)


@pytest.mark.parametrize(
    "question, start, end",
    [
        ("今日", "2025-12-31", "2025-12-31"),
        ("昨日", "2025-12-30", "2025-12-30"),
        ("前天", "2025-12-29", "2025-12-29"),
        ("大前天", "2025-12-28", "2025-12-28"),
        ("昨天到今天", "2025-12-30", "2025-12-31"),
        ("上星期", "2025-12-22", "2025-12-28"),
        ("上周一", "2025-12-22", "2025-12-22"),
        ("上周日", "2025-12-28", "2025-12-28"),
        ("上周到本周", "2025-12-22", "2025-12-31"),
        ("上个月初至今", "2025-11-01", "2025-12-31"),
        ("本周", "2025-12-29", "2025-12-31"),
        ("上个月", "2025-11-01", "2025-11-30"),
        ("上上月", "2025-10-01", "2025-10-31"),
        ("上一季度", "2025-07-01", "2025-09-30"),
        ("本季", "2025-10-01", "2025-12-31"),
        ("最近两周", "2025-12-18", "2025-12-31"),
        ("最近三个月", "2025-10-01", "2025-12-31"),
        ("近半年", "2025-07-01", "2025-12-31"),
        ("过去三个季度", "2025-04-01", "2025-12-31"),
        ("截至2025-02-10近3个月", "2024-12-01", "2025-02-10"),
        ("截至2025-01-15近两季度", "2024-10-01", "2025-01-15"),
    ],
)
def test_snapshot_and_relative_time(question, start, end):
    assert parse_window(question, "paid_gmv")[:2] == (start, end)


@pytest.mark.parametrize(
    "question, start, end",
    [
        ("截至2024年3月1日近三个自然日", "2024-02-28", "2024-03-01"),
        ("截至2025-01-02，过去7天", "2024-12-27", "2025-01-02"),
        ("2025年10月31日往前推7天", "2025-10-25", "2025-10-31"),
        ("2025年10月1日至10月7日，近7天", "2025-10-01", "2025-10-07"),
        ("近三十日截至2025年二月", "2025-01-30", "2025-02-28"),
        ("截至昨日近1天", "2025-12-30", "2025-12-30"),
        ("2024年近三百六十六天", "2024-01-01", "2024-12-31"),
        ("近731天", "2024-01-01", "2025-12-31"),
    ],
)
def test_inclusive_rolling_window(question, start, end):
    assert parse_window(question, "paid_gmv")[:2] == (start, end)


@pytest.mark.parametrize(
    "question, start, cutoff",
    [
        ("截至2025-10-31，近90天高价值客户", "2025-08-03", "2025-10-31"),
        ("截至2025年一季度末高价值客户", "2025-01-01", "2025-03-31"),
        ("2024年第一季度末", "2024-01-02", "2024-03-31"),
        ("近九十天实付>=2000的用户数", "2025-10-03", "2025-12-31"),
        ("2025-10-03 至 2025-12-31 高价值客户", "2025-10-03", "2025-12-31"),
        ("2025年10月底高价值客户", "2025-08-03", "2025-10-31"),
    ],
)
def test_high_value_uses_anchor_instead_of_single_day(question, start, cutoff):
    assert parse_window(question, "high_value") == (start, cutoff, f"截至 {cutoff} 近 90 天")


def test_high_value_all_observable_month_ends():
    for year in (2024, 2025):
        for month in range(3 if year == 2024 else 1, 13):
            first, last, _ = parse_window(f"{year}年{month}月底高价值客户", "high_value")
            assert date.fromisoformat(last) == date(
                year, month, calendar.monthrange(year, month)[1]
            )
            assert (date.fromisoformat(last) - date.fromisoformat(first)).days == 89


def test_high_value_every_cutoff_in_the_two_year_snapshot():
    # The 90th day is the first observable cohort. Never silently clip to Jan 1.
    origin = date(2024, 1, 1)
    for offset in range(366 + 365):
        cutoff = origin + timedelta(days=offset)
        question = f"截至{cutoff}近90天高价值客户"
        if offset < 89:
            with pytest.raises(WindowError):
                parse_window(question, "high_value")
        else:
            first, last, _ = parse_window(question, "high_value")
            assert (first, last) == (str(origin + timedelta(days=offset - 89)), str(cutoff))


@pytest.mark.parametrize(
    "question, metric",
    [
        ("订单配送超过7天的比例", "shipping_delay"),
        ("注册次月留存", "retention"),
        ("下月留存率", "retention"),
        ("销量前三名", "units"),
        ("按月比较去年同期销售额", "paid_gmv"),
    ],
)
def test_non_temporal_numbers_and_metric_words(question, metric):
    assert parse_window(question, metric) == ("2025-01-01", "2025-12-31", "2025 年")


@pytest.mark.parametrize(
    "question",
    [
        "2023年12月",
        "2026Q1",
        "2025年2月29日",
        "2025年1月0日",
        "2025年4月31日",
        "2025年13月",
        "2025年第五季度",
        "2025年十十月",
        "2025年10月1日之前",
        "2025年十月上旬和下旬",
        "2025年12月至1月",
        "2024年3月20日到3月1日",
        "2024年10月到2026年1月",
        "2025年1月或9月",
        "2025年1月至3月到5月",
        "2025年Q1和Q3",
        "2025年Q4环比Q1",
        "2025年初或年末",
        "2025年第三季度11月",
        "昨天和今天",
        "去年上个月",
        "上周和上月",
        "本周六",
        "最近几天",
        "近3周且近7天",
        "近90天和2024年1月到2025年1月",
        "近0天",
        "近1000天",
        "近25个月",
        "2024年近367天",
        "截至2024年2月29日近90天",
        "明年",
        "明日",
        "下一季度",
        "下周",
        "31日",
    ],
)
def test_invalid_or_unobservable_windows_ask_for_clarification(question):
    with pytest.raises(WindowError):
        parse_window(question, "paid_gmv")


@pytest.mark.parametrize(
    "question",
    [
        "近30天高价值客户",
        "近2000天高价值客户",
        "30天高价值客户",
        "近三个月高价值客户",
        "截至2024年2月高价值客户",
        "2025-10-01至2025-12-31高价值客户",
    ],
)
def test_high_value_requires_exactly_ninety_observable_days(question):
    with pytest.raises(WindowError):
        parse_window(question, "high_value")
