"""Paired feedback trial. Calibration receives no references or held-out questions."""

import json
from pathlib import Path

from backend.agent.engine import Agent
from backend.eval.experiments import score_run
from backend.eval.scoring import Expected, rate, reference
from backend.llm import LLMClient
from backend.models import Experience, Feedback
from backend.semantic_layer.catalog import by_id

CALIBRATION = Path(__file__).with_name("feedback_cases.json")
Pair = tuple[Agent, Agent]
Gold = dict[str, list[Expected]]


def _teach(agent: Agent, item: dict) -> Experience:
    """Use the public feedback path. The example does not supply SQL, rows or test IDs."""
    example = agent.ask(item["question"])
    return agent.feedback(
        Feedback(
            run_id=example.id,
            kind="correction",
            term=item["term"],
            metric_id=item["metric_id"],
            note="按已核对的团队叫法绑定标准口径。",
        )
    )


def _restart(agent: Agent) -> Agent:
    return Agent(agent.settings, LLMClient(mode="local"))


def _evaluate(agent: Agent, cases: list[dict], answers: Gold, *, enabled=True) -> list[dict]:
    return [
        score_run(agent.ask(item["question"], memory=enabled), item, answers[item["id"]])
        for item in cases
    ]


def _passed(rows: list[dict]) -> dict:
    return rate(sum(item["passed"] for item in rows), len(rows))


def teach_and_measure(pair: Pair, cases: list[dict]) -> tuple[Pair, dict]:
    """Measure every held-out case after each correction, re-opening both stores each time."""
    samples = json.loads(CALIBRATION.read_text("utf-8"))
    if any(a.memory.list_all() for a in pair):
        raise ValueError("The learning curve needs empty stores")
    if any(set(item) != {"question", "term", "metric_id"} for item in samples):
        raise ValueError("Feedback must contain only the instruction, term and governed ID")
    if {q["question"] for q in cases} & {q["question"] for q in samples}:
        raise ValueError("Calibration and measurement questions must be disjoint")
    answers = [{q["id"]: reference(a.warehouse, q) for q in cases} for a in pair]
    snapshots = []
    samples_by_term = {}
    curve = []
    for count in range(len(samples) + 1):
        if count:
            item = samples[count - 1]
            entry = _teach(pair[0], item)
            _teach(pair[1], item)
            samples_by_term[item["term"]] = entry
            pair = (_restart(pair[0]), _restart(pair[1]))
        rounds = [_evaluate(a, cases, refs) for a, refs in zip(pair, answers, strict=True)]
        snapshots.append(rounds)
        curve.append(
            {
                "count": count,
                "term": samples[count - 1]["term"] if count else "",
                "accuracy": _passed(rounds[0])["pct"],
                "secondary": _passed(rounds[1])["pct"],
                "both": rate(
                    sum(
                        left["passed"] and right["passed"]
                        for left, right in zip(*rounds, strict=True)
                    ),
                    len(cases),
                ),
                "correct": [
                    case["id"] for case, run in zip(cases, rounds[0], strict=True) if run["passed"]
                ],
            }
        )
    cold, warm = snapshots[0], snapshots[-1]
    examples = []
    for idx, item in enumerate(cases):
        (entry,) = [e for name, e in samples_by_term.items() if name in item["question"]]
        outcome = warm[0][idx]
        examples.append(
            {
                "id": item["id"],
                "term": entry.term,
                "metric": by_id(entry.metric_id).title,
                "metric_id": entry.metric_id,
                "training_question": entry.question,
                "training_sql": entry.sql,
                "question": item["question"],
                "cold": cold[0][idx]["status"],
                "warm": outcome["status"],
                "cold_passed": cold[0][idx]["passed"],
                "warm_passed": outcome["passed"],
                "recompiled": bool(
                    outcome["memory"] and outcome["sql"] and entry.sql != outcome["sql"]
                ),
                "paired": outcome["passed"] and warm[1][idx]["passed"],
            }
        )
    return pair, {
        "cold": _passed(cold[0]),
        "warm": _passed(warm[0]),
        "cold_secondary": _passed(cold[1]),
        "warm_secondary": _passed(warm[1]),
        "curve": curve,
        "examples": examples,
    }


def verify_controls(agent: Agent, cases: list[dict], trial: dict) -> dict:
    """Probe non-interference, scope validation, the off switch and persistent revocation."""
    answers = {case["id"]: reference(agent.warehouse, case) for case in cases}
    disabled = _evaluate(agent, cases, answers, enabled=False)
    rows = []
    for case, example, off in zip(cases, trial["examples"], disabled, strict=True):
        rows.append(
            {
                "name": case["id"] + " · 关闭记忆",
                "question": case["question"],
                "passed": not off["memory"]
                and off["status"] == example["cold"]
                and off["passed"] == example["cold_passed"],
            }
        )
        formal = case["question"].replace(example["term"], example["metric"])
        canonical = agent.ask(formal)
        rows.append(
            {
                "name": case["id"] + " · 正式名称",
                "question": formal,
                "passed": bool(
                    not any(m.used for m in canonical.memories)
                    and score_run(canonical, case, answers[case["id"]])["passed"]
                ),
            }
        )
    conflicts = [
        "2025 年严选流水与净 GMV 的差额",
        "2025 年不含华南的二购渗透率",
        "近 30 天各地区星标买家规模",
        "2023 年分渠道看逆向资金占比",
        "2025 年华东、华北履约红线占比",
    ]
    for question in conflicts:
        output = agent.ask(question)
        rows.append(
            {
                "name": "冲突条件",
                "question": question,
                "passed": output.status == "clarify" and not output.sql and not output.rows,
            }
        )
    for example in agent.memory.list_all():
        if not agent.memory.delete(example.id):
            raise ValueError("Failed to revoke stored rule")
    reopened = _restart(agent)
    after = _evaluate(reopened, cases, answers)
    for case, example, rerun in zip(cases, trial["examples"], after, strict=True):
        rows.append(
            {
                "name": case["id"] + " · 删除后重启",
                "question": case["question"],
                "passed": not rerun["memory"]
                and rerun["status"] == example["cold"]
                and rerun["passed"] == example["cold_passed"],
            }
        )
    return {"controls": _passed(rows), "control_cases": rows}


def replay_core(pair: Pair, core: list[dict], original: list[dict]) -> dict:
    """Re-run established business questions with feedback present and audit interference."""
    cases = [c for c in core if c["category"] != "security"]
    before = {c["id"]: c["outcomes"]["full"] for c in original}
    outcomes = []
    for item in cases:
        old = before[item["id"]]
        main = pair[0].ask(item["question"])
        result = score_run(main, item, reference(pair[0].warehouse, item))
        check = {
            "id": item["id"],
            "passed": result["passed"],
            "memory": result["memory"],
            "unchanged": result["sql"] == old["sql"]
            and result["passed"] == old["passed"]
            and not result["memory"],
        }
        if item["category"] == "semantic":
            second = pair[1].ask(item["question"])
            check["secondary"] = score_run(second, item, reference(pair[1].warehouse, item))[
                "passed"
            ]
            check["unchanged"] &= check["secondary"] == old["secondary"] and not any(
                m.used for m in second.memories
            )
        outcomes.append(check)
    return {
        "cases": outcomes,
        "ex": _passed(outcomes),
        "unchanged": rate(sum(r["unchanged"] for r in outcomes), len(cases)),
    }
