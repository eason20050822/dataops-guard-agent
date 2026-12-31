"""Check what a user can actually reproduce, independent of the experiment runner."""

import json
import re
from collections import Counter
from datetime import datetime
from itertools import product
from statistics import median
from textwrap import dedent

import pytest

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.config import Settings
from backend.contracts.compiler import compile_contract
from backend.contracts.verifier import verify_sql
from backend.eval.real_llm import EvidenceClient
from backend.eval.scoring import same_rows
from backend.eval.v3.challenges import untimed
from backend.eval.v3.integrity import ARCHIVE, PROJECT, digest, read_archive
from backend.llm import LLMClient
from backend.llm.client import _extract_sql
from scripts import profile_probes
from scripts.export_v3 import DATA


def test_legacy_unbound_predicate_was_never_a_satisfied_obligation():
    """Review the two archived B03 candidates unchanged, without simulating new answers."""
    archive = json.loads((PROJECT / "backend/eval/real_llm_results.json").read_bytes())
    item = next(c for c in archive["cases"] if c["id"] == "B03")
    contract = compile_contract(ground(item["question"], []))
    original, rewrite = (
        _extract_sql(json.dumps(c["response"], ensure_ascii=False).encode())
        for c in item["guarded"]["calls"]
    )
    first = verify_sql(original, contract)
    revised = verify_sql(rewrite, contract, first)
    for verdict in (first, revised):
        assert not verdict.passed
        assert {"tables", "official"} <= {c.key for c in verdict.checks if c.state == "fail"}
    [where] = revised.changes
    assert where.clause == "WHERE" and where.removed == ("unresolved.is_test = 0",)
    assert not where.lost
    assert dict(item["guarded"]["values"])["家居"] == 402
    assert dict(item["expected"]["values"])["家居"] == 395


def test_documented_counter_can_be_executed_as_printed(tmp_path):
    guide = (PROJECT / "docs/ARCHITECTURE_AND_WALKTHROUGH.md").read_text("utf8")
    sql = re.search(
        r"^   `{3}sql\n(   SELECT COUNT\(\*\) AS joined_rows.*?)\n   `{3}$", guide, re.M | re.S
    )
    assert sql
    agent = Agent(Settings(tmp_path), LLMClient(mode="local"))
    plan = agent.ask(dedent(sql[1]), memory=False, confirm=True)
    assert plan.status == "pending" and not plan.rows
    run = agent.confirm(plan.id)
    assert run.status == "completed" and run.sql == plan.sql
    labs = json.loads((DATA / "contracts.json").read_bytes())["lab"]
    for case in labs:
        # Compare the independently written last SQL with a fresh natural-language query.
        actual = agent.ask(case["question"], memory=False)
        assert actual.status == "completed", case["id"]
        # None asks for a ranking. Compare exact labeled values and multiplicities;
        # the manual grouped example has no ORDER BY, unlike the local planner.
        assert Counter(tuple(row.items()) for row in actual.rows) == Counter(
            tuple(row.items()) for row in case["rows"]
        ), case["id"]
        assert actual.contract_audit.contract.model_dump(mode="json") == case["audit"]["contract"]
    grain = next(x for x in labs if x["id"] == "grain")
    [probe] = grain["audit"]["attempts"][0]["probes"]
    assert run.rows == [{"joined_rows": probe["joined"], "base_keys": probe["distinct_keys"]}]
    assert probe["factor"] == round(probe["joined"] / probe["distinct_keys"], 6)
    direct, distinct = grain["counterfactuals"]
    right = grain["rows"][0]["实付GMV"]
    assert distinct < right < direct
    asked = agent.ask("华东 Q4 含数码商品的订单，整单实付多少？", memory=False)
    assert asked.rows == grain["rows"]
    [counter] = asked.contract_audit.attempts[-1].probes
    assert counter.joined == counter.distinct_keys == probe["distinct_keys"]
    for value in (direct, distinct, right, direct - right):
        assert f"{value:,.2f}" in guide


def test_profile_is_paired_by_query_and_observation():
    record = json.loads(profile_probes.OUTPUT.read_bytes())
    profile_probes.verify(record)
    deltas = []
    for row in record["rows"]:
        deltas.append(median(y - x for x, y, *_ in row["samples"]))
    assert len(deltas) == len({x["sql_sha256"] for x in record["rows"]})
    summary = record["summary"]
    assert round(median(deltas), 3) == summary["paired_delta_ms"]["p50"]
    assert summary["pairs"] == sum(len(r["samples"]) for r in record["rows"])
    guide = (PROJECT / "docs/ARCHITECTURE_AND_WALKTHROUGH.md").read_text("utf8")
    for metric in ("plain_ms", "parallel_ms", "paired_delta_ms", "tail_wait_ms"):
        for cost in summary[metric].values():
            assert f"{cost:.3f} ms" in guide


@pytest.fixture(scope="module")
def archive():
    return read_archive()


def _recorded_client(calls, measured, canonical):
    class PromptReplay(EvidenceClient):
        def generate(self, question, context, **kwargs):
            # study.prepare captures resolve() before bind(), whereas Agent._plan reads
            # the bound display form. Only the five follow-ups have two wordings.
            # Assert both independently, including every byte of the actual request.
            assert question == canonical
            return super().generate(measured, context, **kwargs)

    def take(request):
        assert calls, "Agent tried an extra model call"
        item = calls.pop(0)
        assert request == item["request"]
        return item

    return PromptReplay(take)


def test_full_arm_through_real_agent_entrypoint(tmp_path, archive):
    """Replay recorded candidates under the production conversation, safety and execution path."""
    settings = Settings(tmp_path)
    display = json.loads((DATA / "v3.json").read_bytes())
    contexts = {case["id"]: case["context"] for case in display["cases"] if "context" in case}
    assert len(contexts) == 5
    for row in archive["cases"]:
        case_id = row["id"]
        run = row["arms"]["full"]
        agent = Agent(settings, LLMClient(mode="local"))
        sid = case_id if row["setup"] else None
        for prompt in row["setup"]:
            setup = agent.ask(prompt, memory=False, session_id=sid)
            assert setup.status == "completed" and setup.conversation.committed, case_id
        calls = list(run["calls"])
        canonical = contexts[sid]["resolved_question"] if sid else row["question"]
        assert (canonical != row["resolved"]) == bool(sid)
        agent.llm = _recorded_client(calls, row["resolved"], canonical)
        reply = agent.ask(row["question"], memory=False, session_id=sid)
        assert not calls, case_id
        assert reply.status == run["status"], case_id
        if reply.status == "blocked":
            assert not reply.rows and not reply.sql and reply.contract_audit is None
            continue
        if sid:
            ui_fields = {
                "resolved_question",
                "slots",
                "inherited_slots",
                "overridden_slots",
                "cleared_slots",
                "referenced_entity",
            }
            assert contexts[sid] == reply.conversation.model_dump(mode="json", include=ui_fields)
        evidence = untimed(reply.contract_audit.model_dump(mode="json"))
        assert evidence["contract"] == row["contract"], case_id
        assert evidence["attempts"] == untimed(run["attempts"]), case_id
        assert same_rows([list(r.values()) for r in reply.rows], run["values"], ordered=True), (
            case_id
        )
        if reply.status == "completed":
            assert reply.sql == run["sql"], case_id


def test_dashboard_denominators_and_exact_discordant_pairs(archive):
    """Recount outcomes and enumerate the null sign assignments for the displayed tests."""
    public = json.loads((DATA / "v3.json").read_bytes())
    assert public["sha256"] == digest(ARCHIVE)
    assert public["summary"] == archive["summary"]
    assert public["profile"] == json.loads(profile_probes.OUTPUT.read_bytes())["summary"]
    for split in ("original", "blind"):
        rows = [r for r in public["cases"] if r["split"] == split]
        data = public["summary"]["splits"][split]
        assert len({r["id"] for r in rows}) == len(rows) == 15
        correct_ids = {}
        for arm, stats in data["arms"].items():
            runs = [r["arms"][arm] for r in rows]
            assert all(
                not {"request", "response"} & call.keys()
                and (not call["withheld"] or not call["raw"])
                for run in runs
                for call in run["calls"]
            )
            correct_ids[arm] = {r["id"] for r in rows if r["arms"][arm]["correct"]}
            retries = [run for run in runs if len(run["calls"]) > 1]
            assert stats["n"] == len(rows)
            assert stats["correct"] == len(correct_ids[arm])
            assert stats["retried"] == len(retries)
            assert stats["rescued"] == sum(
                r["calls"][0]["outcome"] != "correct" and r["correct"] for r in retries
            )
            assert stats["silent_cases"] == sum(
                any(c["silent_block"] for c in r["calls"]) for r in runs
            )
            assert stats["silent_events"] == sum(
                c["silent_block"] for r in runs for c in r["calls"]
            )
        assert {(c["left"], c["right"]) for c in data["pairs"]} == {
            ("baseline", "ast"),
            ("baseline", "full"),
            ("ast", "full"),
        }
        assert len(data["pairs"]) == 3
        for comparison in data["pairs"]:
            a, b = (correct_ids[comparison[k]] for k in ("left", "right"))
            assert b - a == set(comparison["wins"])
            assert a - b == set(comparison["losses"])
            n = len(a ^ b)
            observed = abs(len(a) - len(b))
            extreme = sum(abs(sum(x)) >= observed for x in product([-1, 1], repeat=n))
            assert comparison["mcnemar_p"] == extreme / (2**n)
            assert comparison["delta_pp"] == round(100 * (len(b) - len(a)) / 15, 3)


def test_published_report_tables_match_frozen_summary(archive):
    report = (PROJECT / "docs/REAL_LLM_AND_REDTEAM_REPORT.md").read_text("utf8")
    article = (PROJECT / "README.md").read_text("utf8").replace("*", "")
    letters = {"baseline": "A", "ast": "B", "full": "C"}
    for split, label in (("original", "原题"), ("blind", "留出题")):
        data = archive["summary"]["splits"][split]
        scores = []
        for arm, letter in letters.items():
            name = f"{label} {letter}"
            stats = data["arms"][arm]
            ex = f"{stats['correct']}/{stats['n']}"
            scores.append(ex)
            errors = stats["broken_retried"]
            fixed = f"{stats['fixed_execution']}/{errors} · {stats['fixed_answer']}/{errors}"
            retry = f"{stats['rescued']}/{stats['retried']}"
            wrong = stats["wrong_returned"]
            missing = stats["n"] - stats["completed"]
            assert f"| {name} | {ex} | {wrong} | {missing} | {retry} | {fixed} |" in report
            assert (
                f"| {name} | {stats['calls']} | {stats['prompt_tokens']:,} | "
                f"{stats['completion_tokens']:,} | {stats['wall_ms']['mean'] / 1000:.3f} |"
            ) in report
            if arm != "baseline":
                assert (
                    f"| {name} | {stats['semantic_rejections']} | {stats['silent_events']} / "
                    f"{stats['silent_cases']} | {stats['blocked_correct']} | "
                    f"{stats['lost_obligation_events']} |"
                ) in report
        a, c = (data["arms"][key] for key in ("baseline", "full"))
        assert (
            f"{label} | {' | '.join(scores)} | {c['rescued']}/{c['retried']} | "
            f"{a['wrong_returned']} → {c['wrong_returned']} |"
        ) in article
        for pair in data["pairs"]:
            contrast = letters[pair["right"]] + "−" + letters[pair["left"]]
            delta = pair["delta_pp"]
            change = f"{delta:+.2f}" if delta else "0.00"
            lo, hi = pair["ci95_pp"]
            assert (
                f"| {label} | {contrast} | {len(pair['wins'])} / {len(pair['losses'])} / "
                f"{pair['ties']} | {change} | [{lo:.2f}, {hi:.2f}] | "
                f"{pair['mcnemar_p']:g} | {pair['holm_p']:g} |"
            ) in report


def test_observed_device_and_latency_are_for_this_run(archive):
    report = (PROJECT / "docs/REAL_LLM_AND_REDTEAM_REPORT.md").read_text("utf8")
    device = json.loads(ARCHIVE.with_name("device.json").read_bytes())
    assert device["device"] == archive["runtime"]["device"]
    assert device["matched_by_pid_and_adapter_luid"]
    lease = archive["runtime"]["gpu_lease"]

    def utc(stamp):
        # Windows emits 100 ns ticks. Python 3.10 expects up to six fractional digits.
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+Z$", r"\1+00:00", stamp))

    assert (
        utc(lease["acquired_utc"])
        < utc(device["observed_from_utc"])
        < utc(device["observed_to_utc"])
        < utc(lease["released_utc"])
    )
    calls = [c for row in archive["cases"] for run in row["arms"].values() for c in run["calls"]]
    assert len(calls) == len({c["response"]["id"] for c in calls}) == 194
    assert sum(c["latency_ms"] > 35_000 for c in calls) == 153
    total = sum(c["response"]["usage"]["total_tokens"] for c in calls)
    assert f"{total:,} token" in report
    assert digest(ARCHIVE) in report and archive["model"]["sha256"] in report


def test_fanout_example_is_a_real_paired_rescue(archive):
    row = next(r for r in archive["cases"] if r["id"] == "H05")
    ast, full = (row["arms"][a] for a in ("ast", "full"))
    left, right = ast["calls"][1], full["calls"][1]
    assert left["sequence"] == 125 and right["sequence"] == 127
    assert left["request"] == right["request"]
    assert left["response"]["choices"][0]["message"] == right["response"]["choices"][0]["message"]
    assert ast["attempts"][1]["status"] == "accepted" and not ast["correct"]
    assert full["attempts"][1]["status"] == "probe" and full["rescued"]
    assert full["evaluations"][1]["silent_block"]
    bad, good = (a["probes"][0] for a in full["attempts"][1:])
    assert bad["joined"] == 72 and bad["distinct_keys"] == 66
    assert good["joined"] == good["distinct_keys"] == 66
    assert "EXISTS" in full["sql"]
    assert round(ast["values"][0][0], 2) == 3.64
    assert round(full["values"][0][0], 2) == row["expected"]["values"][0][0] == 3.52
