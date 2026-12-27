"""Bind an intent to governed metrics, link schema paths and render the model context."""

import re
from dataclasses import dataclass
from typing import Literal

from backend.agent.filters import reason_condition
from backend.agent.intent import Clarify, Intent, parse_intent
from backend.agent.planner import ITEMS, Context, required_tables
from backend.agent.qualifiers import ChoiceRequired
from backend.models import Experience, Match
from backend.semantic_layer.catalog import by_id, retrieve
from backend.semantic_layer.schema import linked_tables, prompt_schema
from backend.warehouse import TABLES

Variant = Literal["direct", "schema", "full"]
_TOKEN = re.compile(r"[a-zA-Z_]+|\d{1,3}|[^\s]")


@dataclass(frozen=True)
class Grounding:
    intent: Intent | None
    evidence: list[Match]
    context: Context
    prompt: str
    tokens: int
    full_tokens: int


def estimate_tokens(value: str) -> int:
    """Offline proxy; a Chinese character or symbol, 1–3 digits, or a Latin identifier."""
    return len(_TOKEN.findall(value))


def _rules(i: Intent | None, hits: list[Match]) -> list[Match]:
    if i is None:
        return [hit for hit in hits[:3] if hit.score > 0.04]
    keys = [i.metric]
    if i.attribution:
        keys += (
            ["attribution", "refund_rate"]
            if i.metric == "order_count"
            else ["attribution", "batch_attribution", "refund_rate"]
        )
    elif i.metric in {"repeat_rate", "valid_aov"}:
        keys.append("valid_orders")
    elif i.metric in {
        "refund_rate",
        "refund_amount",
        "net_gmv",
        "valid_gmv",
        "refund_ratio",
        "refund_orders",
        "full_refunds",
    }:
        keys.append("refund_cohort")
    elif i.metric in {"high_value", "retention"}:
        keys.append("time_window")
    elif i.metric in {"item_gmv", "units", "gross_profit"}:
        keys.append("order_grain")
    elif i.metric in {"campaign_roi", "campaign_spend"}:
        keys.append("channel_scope")
    if i.cohort == "部分退款订单":
        keys.append("refund_cohort")
    if i.cohort in {"仓内首笔支付订单", "本期首购买家"}:
        keys.append("time_window")
    if i.cohort == "本期复购买家":
        keys.extend(["repeat_rate", "valid_orders"])
    elif i.cohort == "本期注册客户":
        keys.append("new_users")
    if (i.sku or i.batch or i.category) and i.metric not in ITEMS:
        keys.append("order_grain")
    if i.comparison == "同比和环比":
        keys.extend(["yoy", "mom"])
    elif i.comparison and not i.attribution:
        keys.append("yoy" if i.comparison == "同比" else "mom")
    candidates = {match.id: match for match in hits}
    # Explicit links in the business glossary use a zero rank if the expression
    # has no lexical/vector overlap. Never invent a retrieval score.
    return [
        candidates[key]
        if key in candidates
        else Match(**by_id(key).model_dump(), score=0, bm25=0, cosine=0)
        for key in dict.fromkeys(keys)
    ]


def _prompt(schema: list[str], metrics: list[Match], examples: list[Experience]) -> str:
    parts = [
        "SQLite • 数据截止 2025-12-31 • 默认 2025 全年 • 金额人民币，比例乘 100，保留两位。",
        prompt_schema(schema),
    ]
    if metrics:
        parts += ["订单口径按下单日、已支付且非测试账户统计。"] + [
            f"{m.title} | {m.formula} | {m.pitfall}" for m in metrics
        ]
    # Keep only reviewed SQL, never user-authored notes, result rows, or raw prompts.
    # Term examples may only transfer through the typed recompiler. They never
    # inject old filters into prompts for other questions.
    for item in examples[:1]:
        if not item.term and item.score >= 0.8 and len(item.sql) <= 1800:
            parts.append("已审示例（仅参考结构，须重核时间和过滤）\n" + item.sql)
    return "\n".join(parts)


def ground(
    question: str,
    memories: list[Experience],
    *,
    variant: Variant = "full",
    allow_unknown: bool = False,
) -> Grounding:
    hits = retrieve(question, k=12) if variant == "full" else []
    try:
        intent = parse_intent(question, hits)
    except ChoiceRequired:
        raise
    except Clarify:
        if not allow_unknown:
            raise
        intent = None
    metrics = _rules(intent, hits) if variant == "full" else []
    if intent:
        names = required_tables(intent)
    else:
        names = [name for metric in metrics for name in metric.tables]
    tables = list(TABLES) if not names or variant == "direct" else linked_tables(names)
    context = Context(tuple(tables), frozenset(m.id for m in metrics))
    prompt = _prompt(tables, metrics, memories)
    if variant == "full" and intent and (intent.settlement or intent.refund_kind):
        period = "refunds.refund_date" if intent.settlement else "orders.order_date"
        prompt += f"\n本次资金按 {period} 筛选并分组，原订单须已支付且非测试。"
        if intent.refund_kind:
            comparison = ">=" if intent.refund_kind == "全额退款" else "<"
            prompt += f"仅统计 {intent.refund_kind}，要求 refunds.amount {comparison} orders.paid_amount。"
    if variant == "full" and intent:
        if intent.comparison == "同比和环比":
            prompt += (
                "\n每个完整期间分别对齐去年的同一期和上一个自然期。缺基期留空，比例指标用百分点。"
            )
        if intent.series:
            prompt += f"\n{intent.dimension}作为首列，每行一个时间点。将{intent.series.label}分别作为指标列，每个组单独聚合、独立计算分母，缺值显示 NULL。"
        if intent.months:
            prompt += f"\n日期范围仅包括 {intent.period}，不要补齐未选择的月份。"
        if intent.bound:
            prompt += f"\n逐行筛选 {intent.bound.label}，再统计匹配记录数。"
        if intent.day_class:
            prompt += f"\n仅统计 {intent.day_class}，按自然星期筛选，不调整节假日。"
        if intent.cohort == "仓内首笔支付订单":
            prompt += (
                "\n先按用户在整个快照内按下单日和订单编号确定最早的一笔已支付订单，再按统计期筛选。"
            )
        if intent.cohort == "本期首购买家":
            prompt += "\n在整个快照内找首次支付在统计期内的买家，统计其本期全部支付订单。"
        if intent.cohort == "部分退款订单":
            prompt += (
                "\n只统计 0 < refunds.amount < orders.paid_amount 的订单，实付取整单原始金额。"
            )
        if intent.cohort == "本期注册客户":
            prompt += "\n限定 users.signup_date 与 orders.order_date 都在本期。"
        if intent.cohort == "本期复购买家":
            prompt += "\n先按本期整体筛选有效支付订单不少于两单的买家，再计算指定指标。"
        if intent.batch or intent.sku or (intent.category and intent.metric not in ITEMS):
            prompt += f"\n限定商品明细为 {intent.sku or '全部 SKU'}、{intent.batch or '全部批次'}。"
            if intent.category:
                prompt += f"商品品类为 {intent.category}。"
            if intent.metric not in ITEMS:
                prompt += "仅统计包含该明细的订单，使用 EXISTS 取整单，每个订单仅计一次。"
                if intent.exclusive:
                    prompt += "还须用 NOT EXISTS 排除含其他明细的订单。"
        if intent.reason:
            prompt += f"\n退款原因限定为 {reason_condition(intent.reason, prompt=True)}。"
        if intent.ticket_type:
            prompt += f"\n工单限定为 support_tickets.category = '{intent.ticket_type}'。"
        if intent.ticket_date:
            prompt += "\n以 support_tickets.created_at 筛选和分桶，按已支付、非测试订单关联工单。"
    all_schema = _prompt(list(TABLES), [], [])
    return Grounding(
        intent,
        metrics,
        context,
        prompt,
        estimate_tokens(question + prompt),
        estimate_tokens(question + all_schema),
    )
