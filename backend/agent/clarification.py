"""Offer explicit scope choices. A suggestion is never a pre-approved statement."""

import re
from dataclasses import replace

from backend.agent.grounding import ground
from backend.agent.intent import Intent
from backend.agent.planner import compile_sql
from backend.guardrails import check_prompt, guard_sql
from backend.models import Alternative

_FIRST = re.compile(r"(?:首单|首购)(?:用户|买家|客户)|首次购买的?(?:用户|客户)")
_REFUND = re.compile(r"(?:非|未曾?|没有|并非)全额退款(?:订单|单)")
_LOGISTICS = re.compile(
    r"(?:仅看|只看|因)?物流(?:问题|原因)?(?:导致|引起|造成)的?(?=退[款货](?:金)?额)"
)
_RULES = (
    (
        _FIRST,
        (
            ("每人只计仓内首笔支付", "每位买家的仓内首笔支付订单"),
            ("计入本期首购买家的全部支付", "本期首购买家的全部支付订单"),
        ),
    ),
    (
        _REFUND,
        (
            ("保留未退款和部分退款订单", "排除全额退款订单"),
            ("只计部分退款订单", "仅部分退款订单"),
        ),
    ),
    (
        _LOGISTICS,
        (
            ("只计登记为履约延迟的退款", "因履约延迟"),
            ("对照全部登记原因", "按退款原因看"),
        ),
    ),
)


def _compatible(pattern: re.Pattern, left: Intent, right: Intent) -> bool:
    """Only the dimension, metric or population named in the choice may change."""
    if pattern is _FIRST:
        return left.cohort == "仓内首笔支付订单" and replace(left, cohort="本期首购买家") == right
    if pattern is _REFUND:
        return (
            left.metric == "valid_gmv"
            and not left.cohort
            and replace(left, metric="paid_gmv", cohort="部分退款订单") == right
        )
    return (
        left.metric == "refund_amount"
        and left.reason == "履约延迟"
        and not left.dimension
        and replace(left, reason="", dimension="原因") == right
    )


def alternatives(question: str) -> list[Alternative]:
    """Replace exactly one ambiguous phrase and preflight both complete questions."""
    if len(question) > 256:
        return []
    source = question.strip()
    found = [(pattern, choices) for pattern, choices in _RULES if pattern.search(source)]
    if len(found) != 1:
        return []
    pattern, choices = found[0]
    if len(pattern.findall(source)) != 1:
        return []
    output = []
    intents = []
    for label, phrase in choices:
        candidate = pattern.sub(phrase, source, count=1)
        try:
            check_prompt(candidate)
            data = ground(candidate, [])
            if data.intent is None or data.intent.attribution:
                return []
            guard_sql(compile_sql(data.intent, data.context))
            intents.append(data.intent)
        except ValueError:
            return []
        output.append(Alternative(label=label, question=candidate))
    return output if _compatible(pattern, *intents) else []
