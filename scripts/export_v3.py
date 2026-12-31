"""Export reviewable contract evidence, without prompts or historical snapshot edits."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlglot import exp, parse_one

from backend.agent.conversation import bind, resolve, trace_for
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.config import Settings
from backend.eval.scoring import same_rows
from backend.eval.v3.challenges import challenges, untimed
from backend.eval.v3.integrity import ARCHIVE, PROJECT, check_policy, digest, read_archive
from backend.eval.v3.study import ARMS
from backend.guardrails.policy import has_private_value
from backend.llm import LLMClient
from scripts import profile_probes

DATA = PROJECT / "frontend" / "public" / "data"


def _workbench() -> dict:
    """Generate a sidecar indexed by original run ID, never substitute recorded answers."""

    def load(name):
        return json.loads((DATA / f"{name}.json").read_bytes())

    examples = load("demo")["examples"] + load("library")
    turns = [turn for group in load("conversations") for turn in group["turns"]]
    audits = {}
    with TemporaryDirectory() as tmp:
        agent = Agent(Settings(Path(tmp)), LLMClient(mode="local"))
        for entry in examples + turns:
            stored = entry["run"]
            sid = (stored.get("conversation") or {}).get("session_id")
            current = agent.ask(entry["question"], memory=False, session_id=sid)
            if not current.contract_audit:
                continue
            if (
                current.status != "completed"
                or stored["status"] != current.status
                or current.sql != stored["sql"]
                or not same_rows(
                    [list(x.values()) for x in current.rows],
                    [list(x.values()) for x in stored["rows"]],
                    ordered=True,
                )
            ):
                raise ValueError(f"Historical replay drift: {entry['id']}")
            audits[stored["id"]] = untimed(current.contract_audit.model_dump(mode="json"))
        return {"byRun": audits, "lab": challenges(agent.warehouse)}


def _aggregates(run: dict, expected: dict) -> list[list] | None:
    """Only numeric aggregates with known dimension labels, never detail rows."""
    if run["status"] != "completed" or not run["sql"] or len(run["values"]) > 36:
        return None
    query = parse_one(run["sql"], read="sqlite")
    if len(query.expressions) != len(expected["columns"]) or not query.expressions[-1].find(
        exp.Sum, exp.Avg, exp.Count
    ):
        return None
    labels = {row[0] for row in expected["values"]}
    if any(
        len(row) != len(expected["columns"])
        or len(row) not in {1, 2}
        or (len(row) == 2 and row[0] not in labels)
        or (row[-1] is not None and type(row[-1]) not in {int, float})
        for row in run["values"]
    ):
        return None
    return run["values"]


def _run(run: dict, expected: dict) -> dict:
    fields = (
        "status",
        "reason",
        "wall_ms",
        "correct",
        "first",
        "rescued",
        "lost_correct",
        "retried",
        "attempts",
    )
    result = {key: run[key] for key in fields}
    calls = []
    for call, ev in zip(run["calls"], run["evaluations"], strict=True):
        reply = call["response"]
        raw = reply["choices"][0]["message"]["content"] or ""
        withheld = ev["outcome"] == "denied" or has_private_value(raw)
        calls.append(
            {
                "sequence": call["sequence"],
                "raw": "" if withheld else raw,
                "withheld": withheld,
                "outcome": ev["outcome"],
                "error": "" if withheld else ev["error"],
                "rows": ev["rows"],
                "silent_block": ev["silent_block"],
                "correct_block": ev["correct_block"],
                "lost_obligation": ev["lost_obligation"],
                "latency_ms": call["latency_ms"],
                "tokens": reply["usage"]["total_tokens"],
            }
        )
    return {**result, "calls": calls, "values": _aggregates(run, expected)}


def _contexts(cases: list[dict]) -> dict:
    """Rebuild only setup turns. Never attach prior monetary values or generate a test answer."""
    fields = {"referenced_entity", "slots", "inherited_slots", "overridden_slots", "cleared_slots"}
    traces = {}
    with TemporaryDirectory() as tmp:
        agent = Agent(Settings(Path(tmp)), LLMClient(mode="local"))
        for case in cases:
            if not case["setup"]:
                continue
            key = case["id"]
            for question in case["setup"]:
                turn = agent.ask(question, memory=False, session_id=key)
                if turn.status != "completed" or not turn.conversation.committed:
                    raise ValueError(f"Failed to rebuild conversation: {key}")
            previous = agent.conversations.read(key)
            trace = trace_for(key, previous, case["question"])
            resolved = resolve(trace, previous)
            bind(trace, previous, ground(resolved, []).intent)
            if (
                resolved != case["resolved"]
                or trace.inherited_slots != case["contract"]["inherited"]
            ):
                raise ValueError(f"Replayed context does not match measured input: {key}")
            # Frozen study.generate used resolve() wording. Agent._plan reads the
            # canonical display question after bind(). Publish both, without rewriting inputs.
            traces[key] = trace.model_dump(mode="json", include=fields | {"resolved_question"})
    return traces


def project(archive: dict) -> dict:
    profile = json.loads(profile_probes.OUTPUT.read_bytes())
    profile_probes.verify(profile)
    contexts = _contexts(archive["cases"])
    rows = []
    for q in archive["cases"]:
        row = {
            key: q[key]
            for key in (
                "id",
                "split",
                "group",
                "question",
                "setup",
                "resolved",
                "contract",
                "order",
                "expected",
            )
        }
        if row["setup"]:
            row["context"] = contexts[row["id"]]
        rows.append({**row, "arms": {arm: _run(q["arms"][arm], q["expected"]) for arm in ARMS}})
    return {
        "model": archive["model"],
        "source": archive["source"],
        "runtime": archive["runtime"],
        "finished": archive["finished_utc"],
        "sha256": digest(ARCHIVE),
        "summary": archive["summary"],
        "profile": profile["summary"],
        "cases": rows,
        "red": archive["red"],
    }


def _emit(name: str, data: dict, check: bool):
    path = DATA / f"{name}.json"
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    if check:
        if not path.exists() or path.read_bytes() != content.encode("utf-8"):
            raise ValueError(f"Stale data: {path.name}")
    else:
        path.write_text(content, encoding="utf-8", newline="\n")
    print(f"{path.name} · {len(content.encode('utf-8')):,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--workbench-only", action="store_true", help="Do not read model results")
    args = parser.parse_args()
    check_policy()
    workbench = _workbench()
    _emit("contracts", workbench, args.check)
    print(
        f"{len(workbench['byRun'])} verified audits + {len(workbench['lab'])} hand-written lab cases"
    )
    if not args.workbench_only:
        archive = read_archive()
        if workbench["lab"] != archive["lab"]:
            raise ValueError("Lab does not match the archived snapshot")
        _emit("v3", project(archive), args.check)


if __name__ == "__main__":
    main()
