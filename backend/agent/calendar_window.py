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

    @property
    def is_full_month(self) -> bool:
        last = calendar.monthrange(self.end.year, self.end.month)[1]
        return self.start == self.end.replace(day=1) and self.end.day == last


_CN = r"[零〇一二两三四五六七八九十百千]{1,12}"
_NUMBER = re.compile(
    rf"({_CN})(?=(?:个)?(?:自然)?(?:年|月|日|号|天|周|星期|季)|[-~至到](?:{_CN}|\d+)(?:月|日|号|季))"
)
_ROLL_PREFIX = r"(?:最近|近|过去|[往向]前(?:数|倒?推|回溯)?|回溯|回看|倒推|滚动)"
_ROLL = re.compile(rf"{_ROLL_PREFIX}的?(\d+)个?(?:自然)?(日|天|周|星期|月|季度?|年)")
_RANGE = re.compile(
    r"(?<=[年月日号季度周天期初底末份旬\d])[-~至到]"
    r"(?=\d|q\d|[上下]半年|[今昨前][天日]|[上本这]个?(?:月|季|周|星期))"
)
_CONFLICT = "请指定一个连续的统计区间，避免同时使用冲突的时间条件。"
_OUTSIDE = f"查询需要完整的时间范围，当前数仓覆盖 {START} 至 {END}。"
_RELATIVE_MONTH = r"(?:上上?|本|这)个?月"
_MONTH_PART = re.compile(rf"(?:(?<!\d)\d{{1,2}}月份?|{_RELATIVE_MONTH})的?([上中下])旬")
_LAST_WEEK = re.compile(
    rf"最后的?(?:(\d+|{_CN}|几|若干)个?)?(自然|完整的?(?:自然)?)?(?:周|星期|礼拜)|末周"
)
_WEEK_DAY = r"(?:(?:(\d{4})年)?(\d{1,2})[月./-])?(\d{1,2})[日号]?"
_WEEK_DATES = re.compile(rf"\(即?{_WEEK_DAY}[-~至到]{_WEEK_DAY}\)")
_WEEK_ERROR = "请在月份的最后一周后用括号注明起止日，需为月末七天或最后一个完整自然周。"
_EVENT_DATES = {
    "双十一": (11, 11),
    "双11": (11, 11),
    "双十二": (12, 12),
    "双12": (12, 12),
    "618": (6, 18),
    "6.18": (6, 18),
    "国庆": (10, 1),
    "国庆节": (10, 1),
    "元旦": (1, 1),
    "元旦节": (1, 1),
}
_PROMO_DAY = r"6\.?18(?![\d年月日号天周季元块%件笔单名人次位户台张个条])"
_EVENT = re.compile(
    rf"(?:(?P<relative>{_RELATIVE_MONTH})的?)?"
    rf"(?P<name>双(?:十一|十二|11|12)|(?:元旦|国庆)节?|(?<![\da-z./-]){_PROMO_DAY})"
    r"(?P<single>当天|当日|那天)?"
    r"(?:\((?:(?P<month>\d{1,2})月)?(?P<day>\d{1,2})[日号]\))?"
)
_STATED_DATE = re.compile(r"(?<!\d)(\d{1,2})月份?(?:(\d{1,2})[日号])?([^\d年月日号周季旬]*)$")
_EVENT_ERROR = "节日活动的起止日期可能不同，请写明日期范围，或指定固定节日当天。"
_DATE_TOKEN = (
    r"(?:\d{4}年?|q\d|[上下]半年|[上中下]旬"
    r"|(?:第?\d{1,4}|上个?|本|这|昨|今|前)(?:月(?:份)?|[日号天周]|星期|季度?))"
)
_OPEN_END = rf"(?:起|开始|前(?!\d|{_CN})|后(?!续|台|勤)|[-~至到](?:$|[，,。！？?]))"
_JOIN = r"(?:和|与|及|以及|或|、|相比|对比|比较|同比|环比|vs)"
_BOUNDARY_DAY = r"(?:[当今昨][日天]|截止日|起始日|第1[天日]|最后1[天日]|首日|尾日|首尾)"


def _event_date(match: re.Match[str]) -> str:
    # Campaign calendars are not in this warehouse. A date is safe to infer
    # only if the request singles out the actual day of a fixed-date event.
    if not match["single"]:
        raise WindowError(_EVENT_ERROR)
    month, day = _EVENT_DATES[match["name"]]
    if int(match["month"] or month) != month or int(match["day"] or day) != day:
        raise WindowError(_CONFLICT)
    if match["relative"]:
        stated_month = _relative(match["relative"])
        if not stated_month or stated_month.start.month != month:
            raise WindowError(_CONFLICT)
        return f"{stated_month.start.year}年{month}月{day}日"
    # "11月双十一当天" and "11月11日（双11当天）" identify just one
    # observation. Do not coalesce the two endpoints of a range or comparison.
    stated = _STATED_DATE.search(match.string, 0, match.start())
    if not stated or re.search(rf"{_JOIN}|[-~至到初底末]", stated[3]):
        return f"{month}月{day}日"
    if int(stated[1]) != month or (stated[2] and int(stated[2]) != day):
        raise WindowError(_CONFLICT)
    return "" if stated[2] else f"{day}日"


def _validate_qualifiers(q: str) -> None:
    """Reject partial conditions that would otherwise disappear in a successful parse."""
    if re.search(r"春节|除夕|农历|元宵|中秋|端午|清明|黄金周|节假日|假期|黑五", q):
        raise WindowError("当前快照没有活动日历，请用公历日期明确要查的起止日。")
    if re.search(r"\d{1,2}[:：]\d{2}|上午|下午|凌晨|傍晚|晚上|每小时|按小时", q):
        raise WindowError("经营数据的时间粒度是自然日，无法按小时或一天内的时段筛选。")
    if re.search(
        rf"(?:不含|不包[含括]|排除|剔除|去掉|不算){_BOUNDARY_DAY}"
        rf"|{_BOUNDARY_DAY}(?:不含|不计|不算|除外)"
        r"|工作日|周末|第(?!1[天日])\d+(?:周|星期|天|日)|[上下]半个?月|半个(?:月|季度)",
        q,
    ) or re.search(r"年中(?!国)", _ROLL.sub(" ", q)):
        raise WindowError("当前仅支持连续且包含首尾两天的自然日区间，请指定明确起止日。")
    if re.search(rf"{_DATE_TOKEN}(?:初|底|末)?{_OPEN_END}", q):
        raise WindowError("请补充完整的起止日期，或使用「截至某日」表示年初至截止日。")
    for window in _ROLL.finditer(q):
        # A quarter can supply a cutoff, but comparing two distinct windows
        # requires two queries. Never discard an explicit selection silently.
        if re.search(rf"{_DATE_TOKEN}{_JOIN}$", q[: window.start()]) or re.match(
            rf"{_JOIN}{_DATE_TOKEN}|中?的?(?:最后|第)\d+[日天]", q[window.end() :]
        ):
            raise WindowError(_CONFLICT)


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
    q = q.replace("（", "(").replace("）", ")")
    q = re.sub(r"(?:去年|上年)同期", "", q)
    q = re.sub(r"去年|上年", f"{END.year - 1}年", q).replace("今年", f"{END.year}年")
    q = re.sub(r"至今(?!天|日|年)|以来|[至到](?:现在|目前)(?:为止)?", "至今天", q)
    q = re.sub(r"(?:起|开始)[，,]?(?:截止到?|截至|直到|至|到)", "至", q)
    q = q.replace("年度至今", "年至今").replace("首季", "第一季")
    q = re.sub(r"([上下])[一1](?=个?(?:月|周|星期|季))", r"\1", q)
    q = re.sub(rf"{_ROLL_PREFIX}的?半年", "近6个月", q)
    q = q.replace("前半年", "上半年").replace("后半年", "下半年")
    q = re.sub(rf"(?<!\d)(\d{{4}})(?=双|国庆|元旦|{_PROMO_DAY})", r"\1年", q)
    q = re.sub(rf"(?<!\d)(\d{{4}})(?=前|{_CN}(?:月|季))", r"\1年", q)
    q = re.sub(rf"(?<=月)({_CN})(?=$|[的至到~-]|订单|销售)", r"\1日", q)
    q = _NUMBER.sub(_chinese_number, q)
    if re.search(r"年内至今[天日]", q):
        years = re.findall(r"(?<!\d)(\d{2}|\d{4})年年?内至今[天日]", q)
        if any(year not in (str(END.year), str(END.year)[-2:]) for year in years):
            raise WindowError(_CONFLICT)
        q = re.sub(r"年内(?=至今[天日])", "年初", q)
    q = re.sub(r"(?<![\d上个])(?:本|这)?(月|季度?|周)内(?=至今[天日])", r"本\1", q)
    q = re.sub(r"(?<![\dq])2年", "近2年", q) if not _ROLL.search(q) else q
    # Parse ISO dates before abbreviations: 2025年1-3月 denotes three months.
    q = re.sub(r"(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)", r"\1年\2月\3日", q)
    q = re.sub(r"(?<!\d)(\d{4})[./-](\d{1,2})(?!\d)", r"\1年\2月", q)
    q = _EVENT.sub(_event_date, q)
    # Make both endpoints self-describing before splitting them.
    q = re.sub(r"(?<=年)的?(?:前|头)(\d+)个?(月|季)", r"1\2至\1\2", q)
    # In 11月24-11月30, 24 is a day, not the first of two months.
    q = re.sub(r"(?<=月)(\d{1,2})(?=[-~至到]\d{1,2}月)", r"\1日", q)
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
    edges = re.findall(r"(?:年|月|季|q\d|旬的?)([初底末])", q)
    if len(edges) > 1:
        raise WindowError(_CONFLICT)
    if "旬" in q:
        part = _MONTH_PART.search(q)
        if (
            not part
            or q.count("旬") != 1
            or not period.is_full_month
            or (edges and not re.search(r"旬的?[初底末]", q))
        ):
            raise WindowError("请明确一个月份及上旬、中旬或下旬，不要混用多个日期。")
        first, last = {"上": (1, 10), "中": (11, 20), "下": (21, period.end.day)}[part[1]]
        period = _between(period.start.replace(day=first), period.end.replace(day=last))
    if edges:
        day = period.start if edges[0] == "初" else period.end
        return _between(day, day)
    return period


def _annotated_week(q: str, week: re.Match[str]) -> _Period:
    """Validate a parenthesized week instead of defaulting to the entire month."""
    dates = _WEEK_DATES.match(q, week.end())
    if not dates or week[1] not in (None, "1", "一"):
        raise WindowError(_WEEK_ERROR)
    outside = q[: week.start()] + q[dates.end() :]
    if (
        _LAST_WEEK.search(outside)
        or _RANGE.search(outside)
        or re.match(_OPEN_END, q[dates.end() :])
    ):
        raise WindowError(_CONFLICT)
    y1, m1, d1, y2, m2, d2 = dates.groups()
    try:
        inherited = date(int(y1 or y2), 1, 1) if y1 or y2 else None
        month = _endpoint(outside, inherited)
        begin = date(int(y1 or month.start.year), int(m1 or month.start.month), int(d1))
        end = date(int(y2 or month.end.year), int(m2 or month.end.month), int(d2))
    except WindowError:
        raise
    except (ValueError, OverflowError):
        raise WindowError(_WEEK_ERROR) from None
    if (
        not month.is_full_month
        or not month.start <= begin <= end <= month.end
        or (end - begin).days != 6
    ):
        raise WindowError(_WEEK_ERROR)
    # An explicit "自然周" must start on Monday. A plain "最后一周" may
    # instead mean the seven days ending on the last day of that month.
    last_calendar_week = begin.weekday() == 0 and (month.end - end).days < 7
    if not last_calendar_week and (week[2] or end != month.end):
        raise WindowError(_WEEK_ERROR)
    return _between(begin, end)


def _interval(q: str) -> tuple[_Period, bool]:
    """Return the window and whether the question explicitly fixed both boundaries."""
    if week := _LAST_WEEK.search(q):
        return _annotated_week(q, week), True
    parts = _RANGE.split(q)
    if len(parts) > 2:
        raise WindowError(_CONFLICT)
    period = _endpoint(parts[0])
    if len(parts) == 1:
        return period, False
    other = _endpoint(parts[1], period.start)
    period = _between(period.start, other.end)
    if period.start == START and period.end == END:
        period = _Period(START, END, f"{START.year} 至 {END.year} 年")
    return period, True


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
    if len(rolling) > 1:
        raise WindowError(_CONFLICT)
    _validate_qualifiers(q)
    q = _ROLL.sub("", q)
    q = re.sub(r"(?<!\d)(\d{2})年", r"20\1年", q)
    q = re.sub(r"第1[天日]", "初", q)
    q = re.sub(r"最后1[天日]", "末", q)
    if re.search(
        r"前年|[明后][年天日]|下个?(?:月|季|周|星期)|最近|过去|近[几半\d]|[往向]前|倒推|回溯|滚动"
        r"|(?:之|以)[前后]|(?:前|最后)\d+个?(?:月|天|日|季)",
        q,
    ):
        raise WindowError("请指定一个可观测的时间窗口。")
    q = re.sub(r"(?<!\d)第?(\d{1,2})个?季度?", r"q\1", q)
    period, explicit_range = _interval(q)
    if metric == "high_value":
        if (rolling and rolling[0] not in (("90", "天"), ("90", "日"))) or re.search(
            r"(?<!\d)(?!90天)\d+天", q
        ):
            raise WindowError("高价值客户只支持按期末回溯 90 天。")
        rolling = [("90", "天")]
    if rolling:
        n, unit = rolling[0]
        counted = _rolling(period.end, int(n), unit)
        if explicit_range and counted.start != period.start:
            raise WindowError("指定日期区间与回溯窗口不一致，请核对起止日期。")
        period = counted
    elif not explicit_range and re.search(r"截至|截止", q):
        period = _between(date(period.end.year, 1, 1), period.end)
    if not START <= period.start <= period.end <= END:
        raise WindowError(_OUTSIDE)
    return str(period.start), str(period.end), period.label
