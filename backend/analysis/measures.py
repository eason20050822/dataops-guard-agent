"""Shared measure metadata. A SQL alias controls units, never an inferred data range."""

from backend.models import Indicator

from .sandbox import Number, calculate, is_number

_UNIT_GROUPS = {
    "元": (
        "实付GMV",
        "净GMV",
        "有效GMV",
        "退款金额",
        "商品销售额",
        "商品毛利",
        "活动支出",
        "有效客单价",
        "客单价",
        "人均实付",
        "净额变化",
        "新增退款额",
    ),
    "%": (
        "退款率",
        "金额退款率",
        "全额退款率",
        "退款额占比",
        "履约延迟率",
        "工单率",
        "取消率",
        "转化率",
        "次月留存率",
        "复购率",
        "毛利率",
    ),
    "单": ("支付订单数", "有效订单数", "退款单数", "全额退款单数", "转化订单数"),
    "人": ("付费用户数", "新增用户数", "高价值客户数"),
    "人次": ("访客人次",),
    "件": ("销量", "工单数"),
    "次": ("访问量",),
    "天": ("平均配送天数",),
    "小时": ("平均解决时长",),
    "分": ("满意度",),
    "倍": ("投入产出比",),
}
UNITS = {name: unit for unit, names in _UNIT_GROUPS.items() for name in names}
ADDITIVE = {
    "实付GMV",
    "净GMV",
    "有效GMV",
    "退款金额",
    "商品销售额",
    "商品毛利",
    "活动支出",
    "支付订单数",
    "有效订单数",
    "退款单数",
    "全额退款单数",
    "转化订单数",
    "新增用户数",
    "高价值客户数",
    "访客人次",
    "销量",
    "工单数",
    "访问量",
}


def display(value: Number, unit: str) -> str:
    if unit in {"单", "人", "人次", "件", "次", "组", "期"} and value == int(value):
        return f"{value:,.0f} {unit}"
    return f"{value:,.2f}{'' if unit == '%' else ' '}{unit}"


def indicator(
    name: str,
    value: Number | None,
    base: Number | None,
    reference: str,
    comparison: str,
) -> Indicator:
    unit = UNITS[name]
    points = unit == "%"
    delta = None
    hint = ""
    if is_number(base):
        hint = f"{reference} 为 {display(base, unit)}"
        if is_number(value):
            if points:
                delta = calculate("current - previous", current=value, previous=base)
            elif base > 0:
                delta = calculate(
                    "(current - previous) * 100 / previous", current=value, previous=base
                )
            else:
                hint += "，基数非正，未计算增幅"
    return Indicator(
        label=name,
        value=value,
        unit=unit,
        delta=delta,
        delta_unit="个百分点" if points else "%",
        hint=f"{comparison} · {hint}" if comparison and hint else hint,
    )


def change(kpi: Indicator, comparison: str) -> str:
    if kpi.delta is None:
        return ""
    if kpi.delta == 0:
        return f"，{comparison}持平"
    direction = "上升" if kpi.delta > 0 else "下降"
    return f"，{comparison}{direction} {display(abs(kpi.delta), kpi.delta_unit)}"


def movement(delta: Number) -> str:
    if not delta:
        return "持平"
    return ("增加 " if delta > 0 else "减少 ") + display(abs(delta), "元")
