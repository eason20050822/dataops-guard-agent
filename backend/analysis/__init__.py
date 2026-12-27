"""Bounded offline statistics over guarded result rows."""

from backend.agent.intent import Intent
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
        return result
    except SandboxError:
        return fallback(rows)
