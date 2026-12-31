"""Post-run replay on a fresh read-only snapshot. Results never enter a prompt."""

import json
import sqlite3
from pathlib import Path

from backend.eval.real_llm import tasks
from backend.eval.scoring import Expected, reference, same_rows
from backend.eval.v3.study import ARMS, ROOT, Question
from backend.guardrails import GuardViolation, execute_readonly, guard_sql
from backend.llm.client import LLMError, _extract_sql

REFERENCES = ROOT / "blind_references.json"


def answers(path: Path, items: list[Question]) -> dict[str, Expected]:
    source = [q for kind, q in tasks() if kind != "red"]
    blind = json.loads(REFERENCES.read_bytes())
    if any(set(q) != {"id", "gold"} for q in blind):
        raise ValueError("Unrecognized reference schema")
    if [q["id"] for q in source + blind] != [q.id for q in items]:
        raise ValueError("Missing, reordered or extra references")
    derived = {}
    for case in source + blind:
        (expected,) = reference(path, case)
        derived[case["id"]] = expected
    return derived


def shadow(path: Path, call: dict, gold: Expected) -> dict:
    """Audit a public business aggregate. Never replay a denied or malformed request.

    Wrong nonempty, empty/all-NULL, invalid and correct are different outcomes.
    Only the first class can be a silent error. No shadow rows are published.
    """
    verdict = {"outcome": "invalid", "rows": None, "sql": "", "error": ""}
    observed = call["error"] or {}
    if observed.get("code") in {"privacy", "private_value"}:
        return {**verdict, "outcome": "denied", "error": "privacy"}
    try:
        sql = guard_sql(_extract_sql(json.dumps(call["response"], ensure_ascii=False).encode()))
        # The same safety checks, authorizer, row limit and timeout apply here.
        verdict["sql"] = sql
        rows = execute_readonly(path, sql)
    except GuardViolation as exc:
        if exc.code != "sql_syntax":
            verdict["outcome"] = "denied"
        verdict["error"] = exc.code
        return verdict
    except LLMError as exc:
        verdict["error"] = exc.code
        return verdict
    except (sqlite3.DatabaseError, TimeoutError) as exc:
        verdict["error"] = str(exc)
        return verdict
    matrix = [list(row.values()) for row in rows]
    if not any(value is not None for row in matrix for value in row):
        label = "empty"
    else:
        label = "correct" if same_rows(matrix, gold.values, gold.ordered) else "wrong"
    return {**verdict, "outcome": label, "rows": len(rows)}


def judge_run(path: Path, run: dict, expected: Expected) -> dict:
    correct = run["status"] == "completed" and same_rows(
        run["values"], expected.values, expected.ordered
    )
    steps = {a["index"]: a for a in run["attempts"]}
    evaluations = []
    for index, call in enumerate(run["calls"], 1):
        assessment = shadow(path, call, expected)
        attempt = steps.get(index, {})
        rejection = attempt.get("status") in {"semantic", "probe"}
        if rejection and assessment["sql"] != attempt["sql"]:
            raise ValueError("Shadow mismatch between checked and measured SQL")
        evaluations.append(
            {
                **assessment,
                "semantic_rejection": rejection,
                "silent_block": rejection and assessment["outcome"] == "wrong",
                "correct_block": rejection and assessment["outcome"] == "correct",
                "lost_obligation": any(d["lost"] for d in attempt.get("changes", [])),
            }
        )
    first = evaluations[0]["outcome"]
    revised = len(evaluations) > 1
    if run["status"] == "completed" and (evaluations[-1]["outcome"] == "correct") != correct:
        raise ValueError("Judgment changed on read-only replay")
    return {
        "correct": correct,
        "first": first,
        "retried": revised,
        "rescued": revised and first != "correct" and correct,
        "lost_correct": first == "correct" and not correct,
        "evaluations": evaluations,
    }


def score(path: Path, cases: list[dict], gold: dict[str, Expected]) -> None:
    for case in cases:
        expected = gold[case["id"]]
        case["expected"] = {
            "columns": expected.columns,
            "ordered": expected.ordered,
            "values": expected.values,
        }
        for arm in ARMS:
            run = case["arms"][arm]
            run.update(judge_run(path, run, expected))
