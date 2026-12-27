"""Dates that must not silently widen to a month, quarter or snapshot year."""

from datetime import date, timedelta

import pytest

from backend.agent.calendar_window import WindowError, parse_window


@pytest.mark.parametrize(
    ("question", "first", "last"),
    [
        ("截至2025年12月31日往前数90天华东净GMV", "2025-10-03", "2025-12-31"),
        ("截至2025年12月31日向前回溯九十天", "2025-10-03", "2025-12-31"),
        ("到2025年1月2日往前数七个自然日", "2024-12-27", "2025-01-02"),
        ("2024年3月1日向前倒推三天", "2024-02-28", "2024-03-01"),
        ("2024-03-01往前数1日", "2024-03-01", "2024-03-01"),
        ("2024年4月底回看2个月", "2024-03-01", "2024-04-30"),
        ("截至上季度末往前数半年", "2025-04-01", "2025-09-30"),
        ("2025年Q4滚动90天", "2025-10-03", "2025-12-31"),
        ("2025-10-03至2025-12-31往前数90天", "2025-10-03", "2025-12-31"),
        ("年内至今", "2025-01-01", "2025-12-31"),
        ("今年年内至今", "2025-01-01", "2025-12-31"),
        ("本年度至今", "2025-01-01", "2025-12-31"),
        ("本季度至今", "2025-10-01", "2025-12-31"),
        ("月内至今", "2025-12-01", "2025-12-31"),
        ("本周内至今", "2025-12-29", "2025-12-31"),
        ("2025年内到目前为止", "2025-01-01", "2025-12-31"),
        ("2024年初到目前为止", "2024-01-01", "2025-12-31"),
        ("上年", "2024-01-01", "2024-12-31"),
        ("过去两年中", "2024-01-01", "2025-12-31"),
        ("自2025年8月起至9月", "2025-08-01", "2025-09-30"),
        ("2025年9月起截至2025年12月20日", "2025-09-01", "2025-12-20"),
        ("2025年11月1日开始到11月12日", "2025-11-01", "2025-11-12"),
        ("2025年12月21日起，至今", "2025-12-21", "2025-12-31"),
        ("2024年首季度", "2024-01-01", "2024-03-31"),
        ("2025年的头三个月", "2025-01-01", "2025-03-31"),
        ("2025年后半年", "2025-07-01", "2025-12-31"),
    ],
)
def test_explicit_window_never_defaults_to_one_day_or_year(question, first, last):
    assert parse_window(question, "net_gmv")[:2] == (first, last)


def test_every_anchor_counts_the_last_included_day_exactly_once():
    origin = date(2024, 1, 1)
    for offset in range(731):
        anchor = origin + timedelta(days=offset)
        query = f"截至{anchor}往前数90天"
        if offset < 89:
            with pytest.raises(WindowError):
                parse_window(query, "net_gmv")
            continue
        first, last, _ = parse_window(query, "net_gmv")
        assert first == str(anchor - timedelta(days=89))
        assert last == str(anchor)


@pytest.mark.parametrize(
    ("query", "day"),
    [
        ("2025年双十一当天", "2025-11-11"),
        ("2024双11当日", "2024-11-11"),
        ("去年双十二那天", "2024-12-12"),
        ("双12当天", "2025-12-12"),
        ("2025 年 618 当天", "2025-06-18"),
        ("2024 618 当天", "2024-06-18"),
        ("今年6.18当日", "2025-06-18"),
        ("二〇二四年国庆节当天", "2024-10-01"),
        ("2025年元旦当日", "2025-01-01"),
    ],
)
def test_fixed_day_requires_unambiguous_single_day_language(query, day):
    assert parse_window(query, "paid_gmv") == (day, day, day)


@pytest.mark.parametrize(
    "query",
    [
        "2025年华东双十一净GMV",
        "2025年双12大促",
        "2024年618活动期间",
        "2025年国庆假期",
        "今年元旦",
        "2024年春节当天",
        "春节前后七天",
        "端午节当天",
        "2024年中秋假期",
        "2025年周末",
        "2025年第十二周",
        "2025年第一百天",
        "2025年年中",
        "2025年9月12日16:30",
        "2025年10月30日下午",
        "昨天按小时",
        "昨天晚上",
        "上半个月",
        "2025年8月起",
        "2025年8月至",
        "2025-10-01到？",
        "从上月开始",
        "2025Q3后",
        "2025-10-31前",
        "2024年内至今",
        "24年内至今",
        "2025年12月31日往前数七个工作日",
        "近两天不含今天",
        "近七天不含最后一天",
        "往前数30天不包含截止日",
        "近七天，截止日不计",
        "最近90天和Q4",
        "最近90天和第四季度",
        "本季度或过去七天",
        "Q4与往前数90天",
        "近180天的最后一天",
        "2025年12月31日往前数几天",
        "2024年2月29日往前数90天",
        "2025-10-01至2025-12-31往前数90天",
        "近90天和往前数30天",
    ],
)
def test_ambiguous_or_unobservable_qualifiers_cannot_vanish(query):
    with pytest.raises(WindowError):
        parse_window(query, "net_gmv")


@pytest.mark.parametrize(
    "query",
    ["近30天", "往前数89天", "向前推91天", "滚动3个月", "回溯两周", "2024-02-29往前数90天"],
)
def test_new_rolling_spellings_do_not_change_high_value_definition(query):
    with pytest.raises(WindowError):
        parse_window(f"{query}高价值客户", "high_value")


@pytest.mark.parametrize(
    "query",
    ["2025年销量前三名", "2025年前5名商品", "华东实付618元", "2025年618件商品", "配送超过7天"],
)
def test_business_units_and_ranks_are_not_dates(query):
    assert parse_window(query, "order_count")[:2] == ("2025-01-01", "2025-12-31")
