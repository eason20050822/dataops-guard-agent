"""Closed calendar intervals over a frozen snapshot. Never consult the machine clock.

An explicit date can be an observation anchor. Resolve it before applying a
rolling window, and only then validate that the complete cohort is observable.
"""

import calendar
import re
from datetime import date, timedelta
from typing import NamedTuple

from backend.warehouse.generator import END, START


class WindowError(ValueError):
    """A missing, contradictory or unobservable time boundary."""


class _Period(NamedTuple):
    start: date
    end: date
    label: str


_CN = r"[零〇一二两三四五六七八九十百千]{1,12}"
_NUMBER = re.compile(
    rf"({_CN})(?=(?:个)?(?:自然)?(?:年|月|日|号|天|周|星期|季)|[-~至到](?:{_CN}|\d+)(?:月|日|号|季))"
)
_ROLL = re.compile(r"(?:最近|近|过去|往前推?|回溯)的?(\d+)个?(?:自然)?(日|天|周|星期|月|季度?|年)")
_RANGE = re.compile(
    r"(?<=[年月日号季周天期初底末份\d])[-~至到]"
    r"(?=\d|q\d|[上下]半年|[今昨前][天日]|[上本这]个?(?:月|季|周|星期))"
)
_CONFLICT = "请指定一个连续的统计区间，避免同时使用冲突的时间条件。"
_OUTSIDE = f"查询需要完整的时间范围，当前数仓覆盖 {START} 至 {END}。"


def _chinese_number(match: re.Match[str]) -> str:
    # Restrict conversion to temporal expressions. Leave amounts and SKU labels alone.
    digits = match[1].translate(str.maketrans("零〇一二两三四五六七八九", "001223456789"))
    if digits.isdigit():
        return digits
    if not re.fullmatch(r"(?:[1-9]千)?(?:[1-9]百)?0?(?:[1-9]?十)?[0-9]?", digits):
        raise WindowError("无法识别时间中的中文数字，请改用阿拉伯数字。")
    amount = 0
    for unit, factor in (("千", 1000), ("百", 100), ("十", 10)):
        if unit in digits:
            head, digits = digits.split(unit)
            amount += int(head.lstrip("0") or 1) * factor
    return str(amount + int(digits or 0))


def _canonical(q: str) -> str:
    """Expand date notation and shorthand, preserving the original metric text."""
    q = re.sub(r"\s+", "", q.lower()).replace("—", "-").replace("–", "-").replace("～", "~")
    q = re.sub(r"(?:去年|上年)同期", "", q)
    q = q.replace("去年", f"{END.year - 1}年").replace("今年", f"{END.year}年")
    q = re.sub(r"至今(?!天|日|年)|以来|到现在", "至今天", q)
    q = re.sub(r"起(?=[至到])", "", q)
    q = re.sub(r"([上下])[一1](?=个?(?:月|周|星期|季))", r"\1", q)
    q = re.sub(r"(?:最近|近|过去)半年", "近6个月", q).replace("前半年", "上半年")
    q = re.sub(rf"(?<!\d)(\d{{4}})(?=前|{_CN}(?:月|季))", r"\1年", q)
    q = re.sub(rf"(?<=月)({_CN})(?=$|[的至到~-]|订单|销售)", r"\1日", q)
    q = _NUMBER.sub(_chinese_number, q)
    q = re.sub(r"(?<![\dq])2年", "近2年", q) if not _ROLL.search(q) else q
    # Parse ISO dates before abbreviations: 2025年1-3月 denotes three months.
    q = re.sub(r"(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)", r"\1年\2月\3日", q)
    q = re.sub(r"(?<!\d)(\d{4})[./-](\d{1,2})(?!\d)", r"\1年\2月", q)
    # Make both endpoints self-describing before splitting them.
    q = re.sub(r"(?<=年)前(\d+)个?(月|季)", r"1\2至\1\2", q)
    q = re.sub(r"(?<!\d)(\d{1,2})[-~至到](\d{1,2})(月|日|号|季)", r"\1\3至\2\3", q)
    q = re.sub(r"(?<=月)(\d{1,2})(?![\d日号天周季年月个元])", r"\1日", q)
    q = re.sub(r"(?<=日)([至到~-])(\d{1,2})[/-](\d{1,2})(?!\d)", r"\1\2月\3日", q)
    q = re.sub(r"(?<=日)([至到~-])(\d{1,2})(?!\d|日|号|月)", r"\1\2日", q)
    q = re.sub(r"q(\d)[-~至到](\d)(?!\d|月|日)", r"q\1至q\2", q)
    q = re.sub(r"(?<=\d{4})年?[和与及](?=\d{4}(?!\d))", "年至", q)
    return q


def _between(a: date, b: date) -> _Period:
    if a > b:
        raise WindowError("开始日期不能晚于结束日期，请明确注明跨年的年份。")
    return _Period(a, b, str(a) if a == b else f"{a} 至 {b}")


def _months(year: int, first: int, last: int, label: str) -> _Period:
    if not (1 <= first <= last <= 12):
        raise WindowError("月份应在 1 到 12 之间。")
    return _Period(
        date(year, first, 1), date(year, last, calendar.monthrange(year, last)[1]), label
    )


def _relative(q: str) -> _Period | None:
    offsets = {
        "今天": 0,
        "今日": 0,
        "昨天": 1,
        "昨日": 1,
        "前天": 2,
        "前日": 2,
        "大前天": 3,
        "大前日": 3,
    }
    matches = re.findall(
        r"[今昨][天日]|大?前[天日]|(?:本|这|上上?)个?(?:月|季度?|(?:周|星期)[一二三四五六日天]?)",
        q,
    )
    if len(matches) > 1:
        raise WindowError(_CONFLICT)
    if not matches:
        return None
    term = matches[0]
    if term in offsets:
        day = END - timedelta(days=offsets[term])
        return _between(day, day)
    n = term.count("上")
    if "周" in term or "星期" in term:
        monday = END - timedelta(days=END.weekday() + 7 * n)
        if not term.endswith(("周", "星期")):
            day = monday + timedelta(days="一二三四五六日".index(term[-1].replace("天", "日")))
            return _between(day, day)
        return _between(monday, min(monday + timedelta(days=6), END))
    step = 1 if term.endswith("月") else 3
    year, offset = divmod(END.year * 12 + END.month - 1 - n * step, 12)
    month = offset + 1
    if step == 1:
        return _months(year, month, month, f"{year} 年 {month} 月")
    quarter = offset // 3 + 1
    return _months(year, quarter * 3 - 2, quarter * 3, f"{year} Q{quarter}")


def _calendar(q: str, inherited: date | None = None) -> _Period:
    # Count explicit units independently so that an unsupported second selection
    # cannot disappear behind a successful first match.
    years = re.findall(r"(?<!\d)(\d{4})(?!\d|元|块)", q)
    months = re.findall(r"(?<!\d)(\d+)月", q)
    days = re.findall(r"(?<!\d)(\d+)[日号]", q)
    quarters = re.findall(r"q(\d+)", q)
    halves = re.findall(r"[上下]半年", q)
    # The comparison planner derives the previous quarter from the focal one.
    if len(quarters) == 2 and re.search(r"环比|相比|对比|较", q):
        if 1 <= int(quarters[1]) == int(quarters[0]) - 1:
            quarters = quarters[:1]
    if (
        len(years) > 1
        or len(months) > 1
        or len(days) > 1
        or len(quarters) + len(halves) + bool(months or days) > 1
    ):
        raise WindowError(_CONFLICT)
    year = int(years[0]) if years else (inherited or END).year
    if not START.year <= year <= END.year:
        raise WindowError(_OUTSIDE)
    relative = _relative(q)
    if relative:
        if months or days or quarters or halves or (years and relative.end.year != year):
            raise WindowError(_CONFLICT)
        return relative
    if days:
        if not months and not inherited:
            raise WindowError("日期缺少月份，请同时指定月和日。")
        month = int(months[0]) if months else inherited.month
        try:
            day = date(year, month, int(days[0]))
        except (ValueError, OverflowError):
            raise WindowError("日期不存在，请检查月份和天数。") from None
        return _between(day, day)
    if months:
        month = int(months[0])
        return _months(year, month, month, f"{year} 年 {month} 月")
    if quarters:
        quarter = int(quarters[0])
        if not 1 <= quarter <= 4:
            raise WindowError("季度只能是 Q1 到 Q4。")
        return _months(year, quarter * 3 - 2, quarter * 3, f"{year} Q{quarter}")
    if halves:
        first = 1 if halves[0] == "上半年" else 7
        return _months(year, first, first + 5, f"{year} 年{halves[0]}")
    return _months(year, 1, 12, f"{year} 年")


def _rolling(cutoff: date, n: int, unit: str) -> _Period:
    if not 1 <= n <= (END - START).days + 1:
        raise WindowError(_OUTSIDE)
    if unit in ("日", "天", "周", "星期"):
        days = n * (7 if unit in ("周", "星期") else 1)
        return _Period(cutoff - timedelta(days=days - 1), cutoff, f"截至 {cutoff} 近 {days} 天")
    # Count calendar buckets, including the bucket containing the anchor.
    step = 12 if unit == "年" else 1 if unit == "月" else 3
    year, offset = divmod(cutoff.year * 12 + (cutoff.month - 1) // step * step - (n - 1) * step, 12)
    if unit == "年" and cutoff.month == 12 and cutoff.day == 31 and n > 1:
        return _Period(date(year, 1, 1), cutoff, f"{year} 至 {cutoff.year} 年")
    return _between(date(year, offset + 1, 1), cutoff)


def _endpoint(q: str, inherited: date | None = None) -> _Period:
    period = _calendar(q, inherited)
    edges = re.findall(r"(?:年|月|季|q\d)([初底末])", q)
    if len(edges) > 1:
        raise WindowError(_CONFLICT)
    if edges:
        day = period.start if edges[0] == "初" else period.end
        return _between(day, day)
    return period


def parse_window(q: str, metric: str) -> tuple[str, str, str]:
    """Resolve inclusive ISO bounds and the public period label.

    A cutoff alone means year-to-date. Rolling windows and high-value customer
    counts instead use the cutoff as their last included day.
    """
    q = _canonical(q)
    if metric == "high_value":
        # The spend threshold is not a year. Keep explicit date units intact.
        q = re.sub(r"(?<!\d)2000(?![\d年月日号天周季q个]|自然|星期)", "", q)
    if metric == "retention":
        q = q.replace("下月", "次月")
    rolling = _ROLL.findall(q)
    q = _ROLL.sub("", q)
    q = re.sub(r"(?<!\d)(\d{2})年", r"20\1年", q)
    q = re.sub(r"第1[天日]", "初", q)
    q = re.sub(r"最后1[天日]", "末", q)
    if len(rolling) > 1 or re.search(
        r"前年|[明后][年天日]|下个?(?:月|季|周|星期)|最近|过去|近[几半\d]"
        r"|[上中下]旬|(?:之|以)[前后]|(?:前|最后)\d+个?(?:月|天|日|季)",
        q,
    ):
        raise WindowError("请指定一个可观测的时间窗口。")
    q = re.sub(r"(?<!\d)第?(\d{1,2})个?季度?", r"q\1", q)
    parts = _RANGE.split(q)
    if len(parts) > 2:
        raise WindowError(_CONFLICT)
    period = _endpoint(parts[0])
    if len(parts) == 2:
        other = _endpoint(parts[1], period.start)
        period = _between(period.start, other.end)
        if period.start == START and period.end == END:
            period = _Period(START, END, f"{START.year} 至 {END.year} 年")
    if metric == "high_value":
        if (rolling and rolling[0] not in (("90", "天"), ("90", "日"))) or re.search(
            r"(?<!\d)(?!90天)\d+天", q
        ):
            raise WindowError("高价值客户只支持按期末回溯 90 天。")
        rolling = [("90", "天")]
    if rolling:
        n, unit = rolling[0]
        counted = _rolling(period.end, int(n), unit)
        if len(parts) == 2 and counted.start != period.start:
            raise WindowError("指定日期区间与回溯窗口不一致，请核对起止日期。")
        period = counted
    elif len(parts) == 1 and re.search(r"截至|截止", q):
        period = _between(date(period.end.year, 1, 1), period.end)
    if not START <= period.start <= period.end <= END:
        raise WindowError(_OUTSIDE)
    return str(period.start), str(period.end), period.label
