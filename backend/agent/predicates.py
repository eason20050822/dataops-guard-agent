"""Translate a closed set of fact-level filters without accepting SQL expressions."""

import re
from dataclasses import dataclass
from decimal import Decimal

from backend.agent.qualifiers import Clarify

# Aliases point to physical fact fields, not a computed aggregate (e.g. AOV).
_FIELDS = {
    "实付金额": ("o.paid_amount", "元", {"order_count"}),
    "退款金额": ("r.amount", "元", {"refund_orders", "full_refunds"}),
    "解决时长": ("t.resolution_hours", "小时", {"ticket_count"}),
    "满意度": ("t.satisfaction", "分", {"ticket_count"}),
}
_ALIASES = {
    "实付": "实付金额",
    "支付金额": "实付金额",
    "实付额": "实付金额",
    "退款额": "退款金额",
    "处理时长": "解决时长",
    "解决耗时": "解决时长",
}
_OPERATORS = {
    "超过": ">",
    "高于": ">",
    "大于": ">",
    ">": ">",
    "少于": "<",
    "低于": "<",
    "小于": "<",
    "<": "<",
    "不低于": ">=",
    "不少于": ">=",
    "至少": ">=",
    "大于等于": ">=",
    ">=": ">=",
    "不超过": "<=",
    "不高于": "<=",
    "最多": "<=",
    "小于等于": "<=",
    "<=": "<=",
    "等于": "=",
    "=": "=",
}


def _alternatives(terms) -> str:
    return "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))


_CLAUSE = re.compile(
    rf"(?P<field>{_alternatives([*_FIELDS, *_ALIASES])})"
    rf"(?P<op>{_alternatives(_OPERATORS)})"
    r"(?P<value>[0-9]{1,8}(?:\.[0-9]{1,2})?)(?P<unit>元|小时|分)"
)
_WEEKEND = re.compile(
    r"(?<![上本这下])(?:周末|(?:周六|星期六)(?:和|与|、|及)?(?:周日|星期日|星期天))"
)
_EXCLUDE = re.compile(r"(排除|去掉|除去|不含|剔除|不包括|不计)$")


@dataclass(frozen=True)
class Bound:
    field: str
    operator: str
    hundredths: int

    def check(self, metric: str) -> None:
        if (
            type(self.field) is not str
            or type(self.operator) is not str
            or self.field not in _FIELDS
            or self.operator not in _OPERATORS.values()
        ):
            raise Clarify("不支持该条件或比较方式。")
        if type(self.hundredths) is not int or not 0 <= self.hundredths < 10**10:
            raise Clarify("请给出明确的非负阈值，精度最多两位小数。")
        if self.field == "满意度" and not 100 <= self.hundredths <= 500:
            raise Clarify("工单满意度的取值范围是 1 至 5 分。")
        if metric not in _FIELDS[self.field][2]:
            raise Clarify("金额阈值可统计对应订单数，解决时长和满意度阈值可统计工单数。")

    def condition(self, metric: str) -> str:
        self.check(metric)
        column = _FIELDS[self.field][0]
        # Comparison and thresholds share the same fixed-point unit.
        return f"CAST(ROUND({column} * 100) AS INTEGER) {self.operator} {self.hundredths}"

    @property
    def label(self) -> str:
        number = format(Decimal(self.hundredths) / 100, "f")
        return f"{self.field} {self.operator} {number} {_FIELDS[self.field][1]}"


def take_bound(q: str) -> tuple[str, Bound | None]:
    """Only a single stated per-record condition with a matching unit is allowed."""
    if re.search(
        rf"(?:{_alternatives([*_FIELDS, *_ALIASES])})(?:{_alternatives(_OPERATORS)})"
        r"(?:[-+−负正.]|[0-9]+(?:[eE][+-]?[0-9]+|\.[0-9]{3,})|[0-9]{9,})",
        q,
    ):
        raise Clarify("阈值应为非负数，最多八位整数和两位小数。")
    if re.search(r"高价值|高净值|高消费|大客户|累计|合计|总计|人均|单均|平均|复购|留存", q):
        return q, None
    parts = list(_CLAUSE.finditer(q))
    if not parts:
        if re.search(r"(?:实付|退款额|退款金额|满意度|解决时长)(?:最多|少于|等于)[0-9]", q):
            raise Clarify("请写明阈值单位，金额用元、满意度用分、解决时长用小时。")
        return q, None
    if len(parts) != 1 or re.search(r"元(?:角|分|\d)|小时(?:半|\d)|分钟", q):
        raise Clarify("一次可按一个数值条件统计，请分开查询。")
    part = parts[0]
    key = _ALIASES.get(part["field"], part["field"])
    op = _OPERATORS[part["op"]]
    value = int(Decimal(part["value"]) * 100)
    if part["unit"] != _FIELDS[key][1]:
        raise Clarify("金额请用元，解决时长用小时，满意度用分。")
    if key == "实付金额" and op == ">=" and value == 200000 and "单笔" not in q:
        # Preserve the defined high-value customer threshold. A threshold at
        # order grain must be explicit when identical to the 90-day rule.
        return q, None
    if re.search(r"非|不含|剔除|排除|去掉|不算|并非|没有|不满足|未达到", q[: part.start()]):
        raise Clarify("请用正向比较符明确条件，暂不叠加排除条件。")
    rest = q[: part.start()] + q[part.end() :]
    if re.search(r"[0-9]+(?:\.[0-9]+)?(?:元|小时|分)(?!月)|以上|以下|以内|或者|并且|以及", rest):
        raise Clarify("请指定一个数值条件和一个计数指标。")
    return rest, Bound(key, op, value)


def take_day_class(q: str) -> tuple[str, str]:
    """Separate weekday membership from the contiguous outer date interval."""
    parts = list(_WEEKEND.finditer(q))
    if not parts:
        return q, ""
    match = parts[0]
    if len(parts) > 1 or re.search(
        r"工作日|法定|调休|假期|节假日|周末以外|周末除外|上周末|下周末", q
    ):
        raise Clarify("请明确按周六日或周一至周五筛选。数仓没有节假日或调休日历。")
    prefix = q[: match.start()]
    exclude = _EXCLUDE.search(prefix)
    if exclude:
        prefix = prefix[: exclude.start()]
    if re.search(r"非$|最近\d+个?$|近\d+个?$|每个?$|前\d+个?$", prefix):
        raise Clarify("先指定连续日期范围，再注明是否排除周六和周日。")
    rest = prefix + q[match.end() :]
    if re.search(r"星期[一二三四五六日天]|周[一二三四五六日天]", rest):
        raise Clarify("当前只接受一个星期筛选条件。")
    return rest, "周一至周五" if exclude else "周六日"
