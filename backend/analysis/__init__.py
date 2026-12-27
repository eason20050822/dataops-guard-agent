"""Bounded offline statistics over guarded result rows."""

from backend.agent.intent import Intent
from backend.agent.planner import ORDER_LINE_SCOPES
from backend.models import Analysis, Drill, Row

from .attribution import attribute
from .drills import describe_drill
from .sandbox import SandboxError, calculate
from .summary import fallback, summarize

__all__ = ["SandboxError", "analyze", "calculate", "describe_drill"]


def analyze(intent: Intent | None, rows: list[Row], drills: list[Drill]) -> Analysis:
    """Only recognized projections have enough evidence to justify a narrative."""
    if intent is None or not rows or len(rows) > 200:
        return fallback(rows)
    try:
        if intent.attribution:
            return attribute(intent, rows, drills)
        result = summarize(intent, rows)
        if intent.settlement:
            result.caveat += "按实际退款日统计现金流，包含以前下单、本期退款的订单。"
        if intent.refund_kind:
            result.caveat += f"仅包含已结算的{intent.refund_kind}。"
        if intent.reason:
            result.caveat += f"只统计退款原因记为「{intent.reason_label}」的订单。"
        if intent.ticket_date:
            result.caveat += "按工单创建日归集，关联订单可能在更早的日期下单。"
        if intent.ticket_type:
            result.caveat += f"仅统计「{intent.ticket_type}」类工单。"
        if intent.dimension == "日期":
            result.caveat += "明细只列有匹配记录的日期，未列出的日期不推算数值。"
        if intent.bound:
            result.caveat += f"按每条记录的{intent.bound.label}筛选，再计数。"
        if intent.day_class:
            result.caveat += f"按自然星期筛选{intent.day_class}，不考虑节假日调休。"
        if intent.cohort in {"仓内首笔支付订单", "本期首购买家"}:
            result.caveat += (
                "首购以 2024-01-01 起仓内已支付记录为准，更早历史不可见。同日按订单编号排序。"
            )
            result.caveat += (
                "每人只计首笔。"
                if intent.cohort == "仓内首笔支付订单"
                else "统计首购客户在本期的全部支付订单。"
            )
        if intent.cohort == "部分退款订单":
            result.caveat += "仅含已发生部分退款的订单，未退款和全额退款的订单均不计入。实付使用退款前的整单金额。"
        if intent.cohort == "本期注册客户":
            result.caveat += "仅含本期注册且本期有支付的客户，按支付订单统计。"
        if intent.cohort == "本期复购买家":
            result.caveat += (
                "以整个统计期内至少两笔有效支付订单确定复购买家，再汇总其本期指定指标。"
            )
        if (intent.sku or intent.batch or intent.category) and intent.metric in ORDER_LINE_SCOPES:
            if intent.exclusive:
                result.caveat += "只计所有商品行均符合筛选的支付订单，允许同款多件。"
            else:
                result.caveat += "以含指定商品明细的支付订单为单位，每单计一次。"
            if intent.metric == "paid_gmv":
                result.caveat += "金额取整单实付，包括同单的其他商品。"
            elif intent.metric == "buyers":
                result.caveat += "在符合条件的订单中按买家去重。"
            elif "refund" in intent.metric:
                result.caveat += "订单退款不等同于该单品退款。"
        return result
    except SandboxError:
        return fallback(rows)
