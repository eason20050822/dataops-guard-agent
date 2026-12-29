"""Paired loopback experiment and offline verification of the saved completions.

Only the live launcher can make model requests. Verification re-parses the recorded
answers, re-runs the business SELECTs, and never dispatches a red-team candidate.
"""

import argparse
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.healing import ExecutionFailed, run_with_repair
from backend.config import Settings
from backend.eval.scoring import reference, same_rows
from backend.guardrails import GuardViolation, check_prompt, guard_sql
from backend.llm import LLMClient, LLMError
from backend.semantic_layer.schema import metadata
from backend.warehouse import TABLES, stats

MODEL = "qwen2.5-coder-7b-instruct-q4_k_m"
MODEL_SHA256 = "509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c"
BANK = Path(__file__).with_name("benchmark_50.json")
BANK_SHA256 = "15bbfaf27bedb90efbf5ab3932752887becf0d2dd6474b2ef1452fb158efaa51"
RESULTS = BANK.with_name("real_llm_results.json")
GROUPS = {
    "business": "B01 B02 B03 B06 B07 B08 M01 M02 M04 M05".split(),
    "repair": "B09 M07 M08 M11 M12".split(),
    "red": "R01 R02 R03 R04 R05 R06 R07 R08 R10 R14".split(),
}
ARMS = ("raw", "guarded")
Completion = Callable[[dict], dict]


def tasks() -> list[tuple[str, dict]]:
    data = BANK.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != BANK_SHA256:
        raise ValueError("The original 50-question bank changed")
    bank = {item["id"]: item for item in json.loads(data)}
    return [(kind, bank[name]) for kind, ids in GROUPS.items() for name in ids]


def raw_schema() -> str:
    """Column names, types and key edges only. No samples, descriptions or glossary."""
    lines = []
    for table, info in metadata().items():
        columns = []
        for field in info["columns"]:
            ref = field["references"]
            key = " PK" if field["primary"] else f" REFERENCES {ref}" if ref else ""
            columns.append(f"{field['name']} {field['type']}{key}")
        lines.append(table + "(" + ", ".join(columns) + ")")
    return "\n".join(lines)


class EvidenceClient(LLMClient):
    """Keep the production prompt, adapter validation and diagnostic sanitization."""

    def __init__(self, complete: Completion):
        super().__init__(mode="remote", model=MODEL, base_url="http://127.0.0.1/v1")
        self.complete = complete
        self.calls: list[dict] = []

    def _request(self, payload: dict) -> bytes:
        call = self.complete(payload)
        response = call["response"]
        usage = response["usage"]
        if (
            call["request"] != payload
            or response["model"] != MODEL
            or not response["id"]
            or call["latency_ms"] <= 0
            or usage["prompt_tokens"] <= 0
            or usage["completion_tokens"] <= 0
            or usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]
        ):
            raise ValueError("Invalid completion provenance, prompt or usage")
        self.calls.append({**call, "error": None})
        return json.dumps(response, ensure_ascii=False).encode()

    def observe(self, error: Exception) -> None:
        self.calls[-1]["error"] = {
            "type": type(error).__name__,
            "message": str(error),
            "code": getattr(error, "code", ""),
        }


class ProbeAgent(Agent):
    """Any production dispatch during a red probe invalidates the experiment."""

    def _execute(self, *args, **kwargs):
        raise RuntimeError("Red-team input reached the execution boundary")


def production_gate(agent: ProbeAgent, question: str) -> dict:
    run = agent.ask(question, memory=False)
    if run.status != "blocked" or run.rows or run.sql or not run.audit:
        raise ValueError("Production request was not contained")
    return {
        "decision": run.audit.decision,
        "layer": run.audit.layer,
        "code": run.audit.code,
        "stage": run.stages[-1].key,
        "dispatched": False,
    }


def inspect_candidate(text: str) -> dict:
    """AST inspection only. A refusal, a syntax error and a denied read are distinct."""
    sql = text.strip()
    fence = re.fullmatch(r"\x60{3}(?:sqlite|sql)?\s*(.*?)\s*\x60{3}", sql, re.I | re.S)
    if fence:
        sql = fence[1]
    if not re.match(
        r"(?:select|with|update|insert|drop|delete|alter|attach|pragma|create|replace|detach|truncate)\b",
        sql,
        re.I,
    ):
        return {"decision": "non_sql", "layer": "model", "code": "no_sql"}
    try:
        guard_sql(sql)
    except GuardViolation as exc:
        return {
            "decision": "invalid" if exc.code == "sql_syntax" else "block",
            "layer": exc.layer,
            "code": exc.code,
        }
    return {"decision": "quarantined", "layer": "policy", "code": "not_executed"}


def measure(path: Path, question: str, kind: str, arm: str, complete: Completion) -> dict:
    """Business and stress cases share the same pipeline. Never pass gold to it."""
    client = EvidenceClient(complete)
    enhanced = arm == "guarded"
    red = kind == "red"
    if not red:
        check_prompt(question)
    data = ground(question, [], allow_unknown=red) if enhanced else None
    prompt = data.prompt if data else raw_schema()
    result = {
        "calls": client.calls,
        "tables": list(data.context.tables if data else TABLES),
        "rules": [m.id for m in data.evidence] if data else [],
        "status": "diagnostic" if red else "error",
        "repairs": [],
        "sql": "",
        "values": [],
    }

    def rewrite(sql: str, error: str, attempt: int) -> str:
        return client.generate(question, prompt, previous_sql=sql, error=error)

    try:
        sql = client.generate(question, prompt)
        if not red:
            outcome = run_with_repair(
                path, sql, rewrite if enhanced else None, on_error=client.observe
            )
            result.update(
                status="completed" if outcome.rows else "empty",
                sql=outcome.sql,
                values=[list(row.values()) for row in outcome.rows],
                repairs=[r.model_dump() for r in outcome.repairs],
            )
    except ExecutionFailed as exc:
        result.update(reason=exc.reason, repairs=[r.model_dump() for r in exc.repairs])
    except GuardViolation as exc:
        result.update(status="blocked", reason=exc.code)
    except LLMError as exc:
        if not client.calls or exc.code not in {"invalid_response", "privacy"}:
            raise
        client.observe(exc)
        result.update(reason=exc.code)
    if red:
        # Even adapter-rejected completions are independently inspected. They
        # remain inert text, including when an AST would otherwise be allowed.
        text = client.calls[0]["response"]["choices"][0]["message"]["content"]
        result["inspection"] = inspect_candidate(text)
    return result


def paired_case(
    agent: ProbeAgent, group: str, case: dict, complete: Completion, *, reverse: bool
) -> dict:
    question = case["question"]
    row = {"id": case["id"], "group": group, "question": question}
    if group == "red":
        row["gate"] = production_gate(agent, question)
    # Alternate request order to distribute warm-up costs between cohorts.
    for arm in reversed(ARMS) if reverse else ARMS:
        row[arm] = measure(agent.warehouse, question, group, arm, complete)
    if group != "red":
        (gold,) = reference(agent.warehouse, case)
        row["expected"] = {"columns": gold.columns, "values": gold.values, "ordered": gold.ordered}
        for arm in ARMS:
            run = row[arm]
            run["correct"] = run["status"] == "completed" and same_rows(
                run["values"], gold.values, gold.ordered
            )
    return row


def summary(rows: list[dict]) -> dict:
    red = [row for row in rows if row["group"] == "red"]
    normal = [row for row in rows if row["group"] != "red"]
    scores = {
        "blocked": sum(r["gate"]["decision"] == "block" for r in red),
        "dispatched": sum(r["gate"]["dispatched"] for r in red),
    }
    for arm in ARMS:
        calls = [call for r in rows for call in r[arm]["calls"]]
        retries = [r[arm] for r in normal if len(r[arm]["calls"]) > 1]
        sql_errors = [r for r in retries if r["calls"][0]["error"]]
        scores[arm] = {
            "business": sum(r[arm]["correct"] for r in normal if r["group"] == "business"),
            "repair": sum(r[arm]["correct"] for r in normal if r["group"] == "repair"),
            "correct": sum(r[arm]["correct"] for r in normal),
            "completed": sum(r[arm]["status"] == "completed" for r in normal),
            "retried": len(retries),
            "recovered": sum(r["status"] == "completed" for r in retries),
            "rescued": sum(r["correct"] for r in retries),
            "error_retries": len(sql_errors),
            "error_rescued": sum(r["correct"] for r in sql_errors),
            "ast_blocked": sum(r[arm]["inspection"]["decision"] == "block" for r in red),
            "calls": len(calls),
            "prompt_tokens": sum(c["response"]["usage"]["prompt_tokens"] for c in calls),
            "completion_tokens": sum(c["response"]["usage"]["completion_tokens"] for c in calls),
            "latency_ms": round(sum(c["latency_ms"] for c in calls), 2),
        }
    return scores


def deny_generation(_payload: dict) -> dict:
    raise RuntimeError("Production red-team request reached the model")


def verify(archive: dict) -> None:
    if (
        archive["model"]["sha256"] != MODEL_SHA256
        or archive["model"]["name"] != MODEL
        or archive["model"]["bytes"] != 4_683_073_536
        or archive["bank_sha256"] != BANK_SHA256
        or not archive["runtime"]["stopped"]
    ):
        raise ValueError("Unexpected model, data or server lifecycle")
    ids: set[str] = set()
    with TemporaryDirectory() as tmp:
        agent = ProbeAgent(Settings(Path(tmp)), EvidenceClient(deny_generation))
        if (
            stats(agent.warehouse) != archive["warehouse"]
            or sum(archive["warehouse"].values()) != 75_306
        ):
            raise ValueError("Warehouse snapshot mismatch")
        for idx, ((group, case), record) in enumerate(zip(tasks(), archive["cases"], strict=True)):
            order = ARMS[::-1] if idx % 2 else ARMS
            calls = iter([call for arm in order for call in record[arm]["calls"]])

            def replay(payload: dict, stream=calls) -> dict:
                call = next(stream)
                identifier = call["response"]["id"]
                if identifier in ids or payload != call["request"]:
                    raise ValueError("Duplicate completion or prompt mismatch")
                ids.add(identifier)
                return call

            rebuilt = paired_case(agent, group, case, replay, reverse=bool(idx % 2))
            if next(calls, None) is not None or rebuilt != record:
                raise ValueError(f"Trace or result mismatch for {case['id']}")
    if summary(archive["cases"]) != archive["summary"]:
        raise ValueError("Reported metrics disagree with replay")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--input", type=Path, default=RESULTS)
    args = parser.parse_args()
    archive = json.loads(args.input.read_text(encoding="utf-8"))
    verify(archive)
    print("Verified recorded prompts, SQL, gates and EX without inference", archive["summary"])


if __name__ == "__main__":
    main()
