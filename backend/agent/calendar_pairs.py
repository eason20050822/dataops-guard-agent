"""Separate an explicit reference period from a single requested calendar window."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from backend.agent.qualifiers import Clarify
from backend.warehouse.generator import END, START

_PART = re.compile(
    r"(?<![\d.])(?:(?P<year>20\d\d)年?)?"
    r"(?:(?P<month>\d{1,2})月份?|q(?P<q>\d)(?!\d)|第?(?P<quarter>[一二三四\d])季度)"
)
_SAME_DAYS = re.compile(r"上个?月(?:的)?同期")
_LINK = re.compile(r"(?:相比于?|对比|比较|环比|同比|较|(?<![占同环对相])比|vs)$")
_VALUES = str.maketrans("一二三四", "1234")


@dataclass(frozen=True)
class Reference:
    first: date
    last: date

    def comparison(self, first: date, last: date) -> str:
        if type(self.first) is not date or type(self.last) is not date:
            raise Clarify("对照期需要有效的自然日期。")
        if not START <= self.first <= self.last < first <= last <= END:
            raise Clarify("基期应完整早于本期，且两期均需在数仓快照内。")
        distance = (first.year - self.first.year) * 12 + first.month - self.first.month
        width = last.month - first.month + 1
        if first.year != last.year or self.first.year != self.last.year:
            raise Clarify("指定基期时请使用同一自然月内的日期、整月或整季。")
        if (
            first.day == self.first.day == 1
            and last.day == monthrange(last.year, last.month)[1]
            and self.last.day == monthrange(self.last.year, self.last.month)[1]
            and width == self.last.month - self.first.month + 1
            and (width == 1 or (width == 3 and first.month % 3 == self.first.month % 3 == 1))
        ):
            if distance == 12:
                return "同比"
            return "环比" if distance == width else "较基期"
        if (
            distance == width == 1
            and self.first.month == self.last.month
            and (first.day, last.day) == (self.first.day, self.last.day)
        ):
            return "较上月同期"
        raise Clarify("请使用同粒度的两个整月、整季，或指定上月同一日段。")


@dataclass(frozen=True)
class Target:
    """A named month/quarter, or corresponding days in the previous month."""

    year: int = 0
    month: int = 0
    width: int = 0

    def resolve(self, start: str, end: str, requested: str) -> tuple[Reference, str]:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if self.width:
            year = self.year or first.year
            if not self.year and (
                requested == "同比" or (requested == "环比" and first.month == 1)
            ):
                year -= 1
            if not (
                1 <= self.month <= 12 and self.width in {1, 3} and self.month + self.width <= 13
            ):
                raise Clarify("请检查对照月份或季度。")
            final = self.month + self.width - 1
            ref = Reference(
                date(year, self.month, 1), date(year, final, monthrange(year, final)[1])
            )
        else:
            if (first.year, first.month) != (last.year, last.month):
                raise Clarify("上月同期需要指定同一个月内的日段。")
            year, month = divmod(first.year * 12 + first.month - 2, 12)
            days = monthrange(year, month + 1)[1]
            whole = first.day == 1 and last.day == monthrange(first.year, first.month)[1]
            if not whole and last.day > days:
                raise Clarify("上个月没有指定的日期，请缩短日段或对比两个完整月份。")
            ref = Reference(
                date(year, month + 1, first.day), date(year, month + 1, days if whole else last.day)
            )
        kind = ref.comparison(first, last)
        if requested and requested != kind and (requested, kind) != ("环比", "较上月同期"):
            raise Clarify("指定基期与同比或环比不一致，请核对时间或直接使用「相比」。")
        return ref, kind


def take_reference(q: str) -> tuple[str, Target | None]:
    """Keep every population qualifier and drop only an unambiguous reference token."""
    if _SAME_DAYS.search(q):
        if len(_SAME_DAYS.findall(q)) != 1 or "去年同期" in q:
            raise Clarify("一次只比较一个基期。")
        return _SAME_DAYS.sub("", q), Target()
    parts = list(_PART.finditer(q))
    if len(parts) != 2:
        return q, None
    current, previous = parts
    between = q[current.end() : previous.start()]
    rest = q[previous.end() :]
    if not (
        _LINK.search(between)
        or (between.endswith(("与", "和", "跟")) and re.search(r"环比|同比|对比|相比|比较", rest))
    ):
        return q, None
    if (
        bool(current["month"]) != bool(previous["month"])
        or re.search(r"去年同期|[上中下]旬|(?:近|过去|截至|截止|前)\d+|(?:上|本)个?[月季]", q)
        or re.match(r"\d|[初末底]|的?[上中下]旬", rest)
        or re.match(r"\d|[初末底]|的?[上中下]旬", between)
    ):
        raise Clarify("请比较两个完整月份或两个完整季度。")
    if previous["month"]:
        month, width = int(previous["month"]), 1
    else:
        quarter = int((previous["q"] or previous["quarter"]).translate(_VALUES))
        month, width = 3 * quarter - 2, 3
    remaining = q[: previous.start()] + rest
    # "11月份" denotes one specific month here, not a grouped trend.
    return re.sub(r"(?<=\d)月份", "月", remaining), Target(int(previous["year"] or 0), month, width)
