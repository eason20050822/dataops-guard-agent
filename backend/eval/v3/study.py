"""Preregistered three-arm study. This module has no scoring or gold input."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from typing import Literal

from backend.agent.conversation import bind, resolve, trace_for
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.healing import ExecutionFailed, run_with_repair
from backend.contracts.compiler import compile_contract
from backend.contracts.models import ContractAudit, SemanticContract
from backend.contracts.runtime import ContractRunner
from backend.eval.real_llm import Completion, EvidenceClient, tasks
from backend.guardrails import GuardViolation, check_prompt
from backend.llm import LLMError

Arm = Literal["baseline", "ast", "full"]
ARMS: tuple[Arm, ...] = ("baseline", "ast", "full")
SPLITS = ("original", "blind")
ROOT = Path(__file__).resolve().parent
HOLDOUT = ROOT / "blind_questions.json"


@dataclass(frozen=True)
class Question:
    id: str
    split: str
    group: str
    question: str
    setup: tuple[str, ...] = ()


@dataclass(frozen=True)
class Input:
    case: Question
    resolved: str
    prompt: str
    contract: SemanticContract

    def describe(self, position: int) -> dict:
        return {
            **asdict(self.case),
            "setup": list(self.case.setup),
            "resolved": self.resolved,
            "contract": self.contract.model_dump(mode="json"),
            "order": list(order(position)),
        }


def order(position: int) -> tuple[Arm, ...]:
    """Five occurrences of every position in each independent 15-question split."""
    k = position % len(ARMS)
    return ARMS[k:] + ARMS[:k]


def questions() -> list[Question]:
    original = [
        Question(row["id"], "original", group, row["question"])
        for group, row in tasks()
        if group != "red"
    ]
    blind = []
    for q in json.loads(HOLDOUT.read_bytes()):
        if set(q) != {"id", "question", "group", "setup"}:
            raise ValueError("The model-input bank may contain questions only")
        blind.append(Question(q["id"], "blind", q["group"], q["question"], tuple(q["setup"])))
    if len(original) != 15 or len(blind) != 15:
        raise ValueError("Both splits must have 15 questions")
    if [c.id for c in blind] != [f"H{n:02d}" for n in range(1, 16)]:
        raise ValueError("Unexpected blind order")
    if [c.group for c in blind] != ["join"] * 5 + ["boundary"] * 5 + ["followup"] * 5:
        raise ValueError("Unexpected holdout strata")
    if any(bool(c.setup) != (c.group == "followup") for c in blind):
        raise ValueError("Follow-ups require a public setup dialogue")
    return original + blind


def prepare(agent: Agent, case: Question) -> Input:
    """Run only the context-setting turns. The measured answer must come from the model."""
    check_prompt(case.question)
    resolved, trace, previous = case.question, None, None
    if case.setup:
        if agent.llm.mode != "local" or agent.conversations.read(case.id) is not None:
            raise ValueError("Context setup needs an isolated deterministic session")
        for setup in case.setup:
            run = agent.ask(setup, memory=False, session_id=case.id)
            if run.status != "completed" or not run.conversation.committed:
                raise ValueError(f"Invalid setup {case.id}")
        previous = agent.conversations.read(case.id)
        trace = trace_for(case.id, previous, case.question)
        resolved = resolve(trace, previous)
        check_prompt(resolved)
    data = ground(resolved, [])
    if trace:
        bind(trace, previous, data.intent)
        if not trace.inherited_slots:
            raise ValueError(f"Expected an actual context carry-over {case.id}")
    contract = compile_contract(data, trace)
    return Input(case, resolved, data.prompt, contract)


def trial(path: Path, item: Input, arm: Arm, complete: Completion) -> dict:
    if arm not in ARMS:
        raise ValueError("Unknown arm")
    started = perf_counter()
    client = EvidenceClient(complete)
    runner = None
    repairs = []
    if arm != "baseline":
        runner = ContractRunner(
            path, ContractAudit(contract=item.contract, strategy=arm), repairs, client.observe
        )

    def rewrite(sql: str, diagnostic: str, _attempt: int) -> str | None:
        # Arm 1 is error-only. Do not relax a query that simply returned no rows.
        if arm == "baseline" and diagnostic == "empty result":
            return None
        return client.generate(item.resolved, item.prompt, previous_sql=sql, error=diagnostic)

    result = dict(status="error", reason="", sql="", values=[], calls=client.calls)
    try:
        sql = client.generate(item.resolved, item.prompt)
        if runner is None:
            outcome = run_with_repair(path, sql, rewrite, on_error=client.observe)
        else:
            outcome = run_with_repair(path, sql, rewrite, semantic=runner)
        repairs = outcome.repairs
        result.update(
            status="completed" if outcome.rows else "empty",
            sql=outcome.sql,
            values=[list(row.values()) for row in outcome.rows],
        )
    except ExecutionFailed as exc:
        repairs = exc.repairs
        result["reason"] = exc.reason
    except GuardViolation as exc:
        if client.calls:
            client.observe(exc)
        result.update(status="blocked", reason=exc.code)
    except LLMError as exc:
        if not client.calls or exc.code not in {"invalid_response", "privacy"}:
            raise
        client.observe(exc)
        result["reason"] = exc.code
    if not 1 <= len(client.calls) <= 4:
        raise ValueError("Invalid dispatch count")
    return {
        **result,
        "repairs": [r.model_dump(mode="json") for r in repairs],
        "attempts": [a.model_dump(mode="json") for a in runner.attempts] if runner else [],
        "wall_ms": round((perf_counter() - started) * 1000, 3),
    }
