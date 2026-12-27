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
            result.caveat += f"只统计退款原因记为「{intent.reason}」的订单。"
        if intent.ticket_date:
            result.caveat += "按工单创建日归集，关联订单可能在更早的日期下单。"
        if intent.ticket_type:
            result.caveat += f"仅统计「{intent.ticket_type}」类工单。"
        if (intent.sku or intent.batch) and intent.metric in ORDER_LINE_SCOPES:
            result.caveat += (
                "以含指定商品明细的支付订单为单位，每单计一次。订单退款不等同于该单品退款。"
            )
        return result
    except SandboxError:
        return fallback(rows)
