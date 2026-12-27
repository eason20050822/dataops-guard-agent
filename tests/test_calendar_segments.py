"""Ambiguous sub-month windows must not silently expand to the whole month."""

import calendar
from datetime import date, timedelta

import pytest

from backend.agent.calendar_window import WindowError, parse_window
from backend.warehouse.generator import END, START


def _month_ends():
    for year in range(START.year, END.year + 1):
        for month in range(1, 13):
            last = date(year, month, calendar.monthrange(year, month)[1])
            if START <= last.replace(day=1) <= last <= END:
                yield last


def test_three_segments_partition_every_observable_calendar_month():
    for last in _month_ends():
        prefix = f"{last.year}年{last.month}月"
        covered = []
        for part, a, b in (("上旬", 1, 10), ("中旬", 11, 20), ("下旬", 21, last.day)):
            first, end = last.replace(day=a), last.replace(day=b)
            result = parse_window(f"{prefix}{part}订单数", "order_count")
            assert result == (str(first), str(end), f"{first} 至 {end}")
            covered.extend(
                range(date.fromisoformat(result[0]).day, date.fromisoformat(result[1]).day + 1)
            )
        assert covered == list(range(1, last.day + 1))


@pytest.mark.parametrize(
    "query,first,last",
    [
        ("二〇二四年二月份的下旬", "2024-02-21", "2024-02-29"),
        ("今年二月下旬", "2025-02-21", "2025-02-28"),
        ("2025-11 上旬", "2025-11-01", "2025-11-10"),
        ("上个月的中旬", "2025-11-11", "2025-11-20"),
        ("2024年12月下旬至2025年1月上旬", "2024-12-21", "2025-01-10"),
        ("截至2025年二月中旬", "2025-01-01", "2025-02-20"),
        ("十一月中旬第一天", "2025-11-11", "2025-11-11"),
        ("去年二月下旬的最后一天", "2024-02-29", "2024-02-29"),
    ],
)
def test_month_segments_support_calendar_notation_and_endpoints(query, first, last):
    assert parse_window(query, "net_gmv")[:2] == (first, last)


@pytest.mark.parametrize(
    "query",
    [
        "上旬",
        "去年中旬",
        "2025年下旬",
        "2025年第三季度中旬",
        "2025年11月上旬或中旬",
        "2025年11月上旬和12月下旬",
        "2025年11月上旬23日",
        "2025年11月初下旬",
        "2025年13月上旬",
        "2024年11月下旬到10月上旬",
        "2025年11月中旬前",
        "2025年11月下旬后",
        "2025年11月上旬至",
    ],
)
def test_missing_or_conflicting_month_parts_need_clarification(query):
    with pytest.raises(WindowError):
        parse_window(query, "net_gmv")


@pytest.mark.parametrize(
    "query,day",
    [
        ("2025年11月双十一当天的净GMV", "2025-11-11"),
        ("二〇二四年十一月份的双11当日", "2024-11-11"),
        ("2024-11 华东双十一当天", "2024-11-11"),
        ("2024年11月11日（双十一当天）", "2024-11-11"),
        ("2024年11月双十一当天（11月11日）", "2024-11-11"),
        ("上个月的双11当日", "2025-11-11"),
        ("本月双12当天", "2025-12-12"),
        ("今年12月双十二那天", "2025-12-12"),
        ("2024年六月618当天", "2024-06-18"),
        ("2025年6月6.18当天", "2025-06-18"),
        ("2025年10月国庆节当天", "2025-10-01"),
        ("去年一月元旦当日", "2024-01-01"),
    ],
)
def test_matching_month_and_fixed_event_resolve_to_one_day(query, day):
    assert parse_window(query, "net_gmv") == (day, day, day)


def test_event_coalescing_preserves_separate_range_endpoints():
    assert parse_window("2025年11月10日至双11当天", "net_gmv")[:2] == (
        "2025-11-10",
        "2025-11-11",
    )
    assert parse_window("2024年11月双十一当天至12月双十二当天", "net_gmv")[:2] == (
        "2024-11-11",
        "2024-12-12",
    )


@pytest.mark.parametrize(
    "query",
    [
        "2025年10月双十一当天",
        "2025年11月双十二当天",
        "2025年11月12日（双十一当天）",
        "2025年11月双十一当天（11月12日）",
        "2025年11月双十一当天（12月11日）",
        "上个月双十二当天",
        "2025年11月上旬双十一当天",
        "2025年11月和双十一当天",
        "2025年11月双十一",
        "2025年十一月双11大促期间",
        "2025年6月618活动期",
        "2024年10月国庆节假期",
    ],
)
def test_conflicting_events_or_unspecified_campaign_duration_need_clarification(query):
    with pytest.raises(WindowError):
        parse_window(query, "net_gmv")


def test_last_seven_days_and_last_calendar_week_across_the_snapshot():
    for end in _month_ends():
        prefix = f"{end.year}年{end.month}月"
        sunday = end - timedelta(days=(end.weekday() + 1) % 7)
        for name, last in (("最后一周", end), ("最后一个自然周", sunday)):
            first = last - timedelta(days=6)
            query = f"{prefix}{name}（{first.day}日至{last.day}日）"
            assert parse_window(query, "net_gmv") == (str(first), str(last), f"{first} 至 {last}")


@pytest.mark.parametrize(
    "query,first,last",
    [
        ("2025年11月最后一周（11月24日至30日）", "2025-11-24", "2025-11-30"),
        ("2025年十一月的最后一周(二十四号到三十号)", "2025-11-24", "2025-11-30"),
        ("2025-11最后1周 (2025-11-24 ~ 2025-11-30)", "2025-11-24", "2025-11-30"),
        ("2025年11月最后一周（11-24~11-30）前十名", "2025-11-24", "2025-11-30"),
        ("2025年11月最后一个星期（11月24-11月30）", "2025-11-24", "2025-11-30"),
        ("2024年二月最后一周（2月23日～29日）", "2024-02-23", "2024-02-29"),
        ("2025年12月最后一个完整周（即12/22至12/28）", "2025-12-22", "2025-12-28"),
    ],
)
def test_explicit_week_notation(query, first, last):
    assert parse_window(query, "net_gmv")[:2] == (first, last)


@pytest.mark.parametrize(
    "query",
    [
        "2025年11月最后一周",
        "上个月最后一个星期",
        "2025年11月最后一周（11月24日）",
        "2025年11月最后一周（11月24日至30日",
        "2025年11月最后两周（24日至30日）",
        "2025年11月最后两个完整周（24日至30日）",
        "2025年11月最后几周",
        "2025年11月最后一周（11月25日至30日）",
        "2025年11月最后一周（11月23日至30日）",
        "2025年11月最后一周（11月30日至24日）",
        "2025年11月最后一周（11月17日至23日）",
        "2025年11月最后一周（11月25日至12月1日）",
        "2025年11月最后一周（12月25日至31日）",
        "2025年11月最后一周（2024年11月24日至30日）",
        "2025年11月上旬最后一周（4日至10日）",
        "2025年2月最后一周（23日至29日）",
        "2025年12月最后一个自然周（25日至31日）",
        "2025年11月最后一周（24日至30日）和12月",
        "2025年11月最后一周（24日至30日）近3天",
        "2025年11月最后一周（24日至30日）后",
    ],
)
def test_incomplete_or_contradictory_week_never_falls_back_to_a_month(query):
    with pytest.raises(WindowError):
        parse_window(query, "net_gmv")
