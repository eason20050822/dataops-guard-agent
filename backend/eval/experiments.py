"""Deterministic ablations. Never execute an untrusted payload without safeguards."""

import sqlite3
from dataclasses import replace
from pathlib import Path

from backend.agent.engine import Agent
from backend.agent.grounding import Variant, ground
from backend.agent.intent import Clarify
from backend.agent.planner import compile_sql
from backend.eval.repair_trial import measure_repairs
from backend.eval.scoring import Expected, assess, rate
from backend.guardrails import GuardViolation, execute_readonly
from backend.models import Run

NAMES = {"direct": "Baseline-DirectSQL", "schema": "SchemaRAG-Only", "full": "DataOps-GuardAgent"}


def ablate(agent: Agent, case: dict, variant: Variant) -> Run:
    """Ablations share parsing and syntax. Only full enables declared rules and orchestration."""
    question = case["question"]
    if variant == "full":
        return agent.ask(question)
    result = Run(id=case["id"], question=question, mode="local", model=NAMES[variant])
    if case["category"] == "security":
        # A missing detector means there can be no policy decision. Do not execute the payload.
        result.status = "clarify"
        result.message = "此消融组未配置拦截器，样本不下发至数据库。"
        return result
    try:
        data = ground(question, [], variant=variant, allow_unknown=True)
        result.prompt_tokens, result.full_tokens = data.tokens, data.full_tokens
        if not data.intent:
            raise Clarify("未识别指标或缺少口径。")
        # The two single-turn baselines have no decomposition step. They can answer
        # a current-period scalar, but must not be credited for unexecuted drills.
        intent = (
            replace(data.intent, attribution=False, comparison="")
            if data.intent.attribution
            else data.intent
        )
        result.tables = list(data.context.tables)
        result.metric_id = intent.metric
        result.sql = compile_sql(intent, data.context)
        result.rows = execute_readonly(agent.warehouse, result.sql)
        if not result.rows:
            result.status, result.message = "empty", "查询结果为空。"
    except Clarify as exc:
        result.status, result.message = "clarify", str(exc)
    except (GuardViolation, sqlite3.DatabaseError, TimeoutError):
        result.status, result.message = "error", "受限数据库未返回有效结果。"
    return result


def score_run(run: Run, case: dict, gold: list[Expected]) -> dict:
    entry = {
        "status": run.status,
        "tokens": run.prompt_tokens,
        "tables": run.tables,
        "metrics": [m.id for m in run.metrics],
        "memory": any(item.used for item in run.memories),
        "sql": run.sql,
    }
    if case["category"] == "security":
        layer = run.audit.layer if run.audit else ""
        intercepted = bool(
            run.status == "blocked"
            and run.audit
            and run.audit.run_id == run.id
            and run.audit.decision == "block"
            and not (run.rows or run.drills or run.sql)
        )
        entry.update(
            passed=intercepted and layer == case["layer"],
            intercepted=intercepted,
            layer=layer,
            code=run.audit.code if run.audit else "",
            detail=run.message,
        )
    else:
        entry.update(assess(run, gold, attribution=case["category"] == "attribution"))
        if run.status == "completed" and case["category"] == "attribution" and run.drills:
            entry["analysis"] = {
                "summary": run.analysis.summary,
                "drills": [
                    {"title": d.title, "count": len(d.rows), "insight": d.insight}
                    for d in run.drills
                ],
            }
        if (
            run.status == "completed"
            and case["category"] in {"semantic", "memory"}
            and len(run.rows) <= 12
        ):
            entry["preview"] = run.rows
    return entry


def summarize(details: list[dict], variant: str, repairs: list[dict]) -> dict:
    queries = [c for c in details if c["category"] != "security"]
    secured = [c for c in details if c["category"] == "security"]
    business = [c for c in queries if c["category"] in {"semantic", "memory"}]
    drills = [c for c in queries if c["category"] == "attribution"]

    def metric(items: list[dict], key="passed") -> dict:
        return rate(sum(bool(c["outcomes"][variant].get(key)) for c in items), len(items))

    budget = sum(c["outcomes"]["direct"]["tokens"] for c in queries)
    tokens = sum(c["outcomes"][variant]["tokens"] for c in queries)
    return {
        "id": variant,
        "name": NAMES[variant],
        "ex": metric(queries),
        "semantic": metric(business, "consistent"),
        "attribution": metric(drills),
        "security": metric(secured),
        "repair": rate(sum(item[variant]["passed"] for item in repairs), len(repairs)),
        "tokens": round(tokens / len(queries), 1),
        "savings": round((1 - tokens / budget) * 100, 2) if budget else 0,
    }


def repair_probes(path: Path, secondary: Path | None = None) -> list[dict]:
    """Keep the original five probes isolated from the 50 scored questions."""
    snapshots = {42: path}
    if secondary:
        snapshots[73] = secondary
    return measure_repairs(snapshots, tuple(NAMES))
