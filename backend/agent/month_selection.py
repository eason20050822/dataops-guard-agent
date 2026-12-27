"""Explicit sets of whole months. Keep a single snapshot year and one grouping axis."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from backend.agent.qualifiers import Clarify

_MONTH = r"(?<!\d)\d{1,2}月份?(?!\d|[初底末旬]|的?[上中下]旬)"
_MORE = rf"(?:(?:和|与|及|、){_MONTH})"
_EXCLUDE = re.compile(rf"(?:除了?|除去)({_MONTH}{_MORE}*)(?:以外|之外|外)|({_MONTH}{_MORE}*)除外")
_INCLUDE = re.compile(rf"({_MONTH}{_MORE}+)")
_GROUP = re.compile(r"分别|各自|按月|逐月|分月|每个?月|各月")


@dataclass(frozen=True)
class MonthSelection:
    values: tuple[int, ...]
    exclude: bool = False

    def chosen(self, start: str, end: str) -> tuple[int, ...]:
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        if (
            a.year != b.year
            or a.day != 1
            or b.day != monthrange(b.year, b.month)[1]
            or type(self.exclude) is not bool
            or type(self.values) is not tuple
            or not self.values
            or any(type(v) is not int or not a.month <= v <= b.month for v in self.values)
            or len(set(self.values)) != len(self.values)
        ):
            raise Clarify("指定的月份须属于同一统计年度内的完整月份，且不能重复。")
        selected = tuple(
            m for m in range(a.month, b.month + 1) if (m in self.values) != self.exclude
        )
        if not selected:
            raise Clarify("移除指定月份后没有完整月份可统计。")
        return selected

    def label(self, start: str, end: str) -> str:
        selected = self.chosen(start, end)
        return start[:4] + " 年 " + "、".join(str(m) for m in selected) + " 月"

    def predicate(self, start: str, end: str, day: str) -> str:
        # Preserve a year-month key in both the filter and the grouped result.
        names = ", ".join(f"'{start[:4]}-{m:02}'" for m in self.chosen(start, end))
        return f"SUBSTR({day},1,7) IN ({names})"


def take_months(q: str) -> tuple[str, MonthSelection | None]:
    excluded = _EXCLUDE.search(q)
    match = excluded or _INCLUDE.search(q)
    if not match:
        return q, None
    plain = q[: match.start()] + q[match.end() :]
    # Reject nested or mixed selectors rather than interpreting a missing year
    # or treating the remaining date as an observation cutoff.
    if (
        re.search(
            r"\d月|上月|本月|去年同期|上个?月|[日号]到|(?:过去|最近|近|前|截止|截至)\d|[至到~-]$",
            plain,
        )
        or (match.start() and q[match.start() - 1] in "至到~-近前后")
        or re.match(r"[-~至到或]", q[match.end() :])
    ):
        raise Clarify("请在同一年内明确列出需要的整月，避免同时使用日期范围或其他月份。")
    if not excluded:
        if _GROUP.search(q):
            plain += "按月"
        elif not re.search(r"合计|共计|总共|一共|汇总|合并", q):
            raise Clarify("请明确这些月份需要分别统计，还是合计。")
    text = match[1] or match[2]
    months = tuple(int(m) for m in re.findall(r"\d{1,2}", text))
    return plain, MonthSelection(months, exclude=bool(excluded))
