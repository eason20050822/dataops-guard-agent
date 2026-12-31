"""An edited memory can narrow a metric only through a known definition.

The original question is bound from the server's receipt. Stored edits never
change the contract of a later question. Every recall is independently checked.
"""

from dataclasses import replace
from pathlib import Path

from backend.agent.grounding import Grounding, _rules, ground
from backend.agent.intent import Clarify
from backend.agent.planner import Context, required_tables
from backend.contracts.compiler import compile_contract
from backend.contracts.models import ContractAudit
from backend.contracts.runtime import ContractRunner
from backend.contracts.verifier import verify_sql

# Explicit human correction from paid to valid. No inference from free text.
_REFINEMENTS = {"paid_gmv": "valid_gmv", "order_count": "valid_orders", "aov": "valid_aov"}


def review_rows(path: Path, question: str, sql: str, audit: ContractAudit) -> list[dict]:
    original = audit.contract
    binding = original
    if original.metric in _REFINEMENTS and not verify_sql(sql, original).passed:
        info = ground(question, [])
        if not info.intent or info.intent.metric != original.metric or original.reviewed_metric:
            raise Clarify("请核对反馈与已确认的团队口径。")
        narrower = replace(info.intent, metric=_REFINEMENTS[original.metric])
        evidence = _rules(narrower, [])
        context = Context(tuple(required_tables(narrower)), frozenset(hit.id for hit in evidence))
        binding = compile_contract(Grounding(narrower, evidence, context, "", 0, 0))

        # Slot parsing and same-family refinements must preserve all old rules.
        def obligations(contract):
            return {(r.key, r.clause, r.alternatives, r.scope) for r in contract.requirements}

        if (
            binding.grain != original.grain
            or binding.dimension != original.dimension
            or not obligations(original).issubset(obligations(binding))
        ):
            raise Clarify("纠偏不能改变原问题的筛选条件或粒度。")
    runner = ContractRunner(path, ContractAudit(contract=binding))
    return runner.execute(sql, None).rows
