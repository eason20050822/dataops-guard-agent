"""Unit tests use only hand-written SQL. The archival collector requires a real service."""

from collections import Counter
from copy import deepcopy

import pytest

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval.real_llm import MODEL
from backend.eval.scoring import Expected
from backend.eval.v3.challenges import FIXTURES, challenges
from backend.eval.v3.judge import judge_run
from backend.eval.v3.replay import replay_trial, validate_sequence, validate_telemetry
from backend.eval.v3.statistics import aggregate, exact_mcnemar, holm, paired, resamples, summary
from backend.eval.v3.study import ARMS, Question, order, prepare, trial
from backend.llm import LLMClient

QUESTION = "2025年华东支付订单数"
QUERY = (
    "SELECT COUNT(*) AS paid_orders FROM orders o JOIN users u ON u.user_id=o.user_id "
    "WHERE o.status='paid' AND u.is_test=0 AND u.region='华东' AND o.order_date LIKE '2025-%'"
)


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("study")), LLMClient(mode="local"))


def scripted(*statements):
    answers = iter(statements)

    def complete(payload):
        return {
            "latency_ms": 0.001,
            "request": payload,
            "response": {
                "id": "unit-test-only",
                "model": MODEL,
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "choices": [{"message": {"content": next(answers)}, "finish_reason": "stop"}],
            },
        }

    return complete


def synthetic(agent, question, arm, *statements):
    item = prepare(agent, Question("unit-test", "blind", "unit-test", question))
    run = trial(agent.warehouse, item, arm, scripted(*statements))
    control = agent.ask(question, memory=False)
    expected = Expected(
        0, list(control.rows[0]), False, [list(row.values()) for row in control.rows]
    )
    run.update(judge_run(agent.warehouse, run, expected))
    validate_telemetry(run)
    replay_trial(agent.warehouse, item, arm, run, expected)
    return item, run, expected


def test_equal_prompts_and_effect_of_probe_isolation(agent):
    _, _, question, sql = FIXTURES[0]
    runs = {a: synthetic(agent, question, a, sql[0], sql[-1])[1] for a in ARMS}
    assert all(
        r["calls"][0]["request"] == runs["baseline"]["calls"][0]["request"] for r in runs.values()
    )
    assert not runs["baseline"]["correct"] and not runs["baseline"]["retried"]
    assert not runs["ast"]["correct"] and not runs["ast"]["retried"]
    assert not runs["ast"]["attempts"][0]["probes"]
    assert runs["full"]["rescued"] and runs["full"]["correct"]
    assert runs["full"]["evaluations"][0]["silent_block"]


def test_lab_reproduces_wrong_totals_and_distinguishes_true_zero(agent):
    grain, drift, typo, zero = challenges(agent.warehouse)
    direct, value_distinct = grain["counterfactuals"]
    total = grain["rows"][0]["实付GMV"]
    assert direct > total > value_distinct
    assert all(item["source"] == "handwritten" for item in (grain, drift, typo, zero))
    losses = {x["clause"] for x in drift["audit"]["attempts"][1]["changes"] if x["lost"]}
    assert {"WHERE", "FROM", "GROUP BY"} <= losses
    assert {p["kind"] for p in typo["audit"]["attempts"][0]["probes"]} == {"enum", "date"}
    assert zero["rows"] == [{"支付订单数": 0}]
    assert zero["audit"]["attempts"][0]["status"] == "accepted"


def test_recovered_execution_is_not_recovered_ex(agent):
    _, row, _ = synthetic(
        agent,
        QUESTION,
        "baseline",
        "SELECT a_missing_column FROM orders",
        "SELECT COUNT(*) FROM orders",
    )
    stats = aggregate([row], [[0]] * 10)
    assert stats["fixed_execution"] == 1 and stats["fixed_answer"] == 0
    assert stats["wrong_returned"] == 1
    assert stats["after_retry_completed"] == 1 and stats["rescued"] == 0
    assert stats["semantic_rejections"] == stats["silent_events"] == 0


def test_semantics_only_repairs_reject_false_positive_and_track_regression(agent):
    _, row, _ = synthetic(
        agent,
        QUESTION,
        "ast",
        QUERY.replace("COUNT(*)", "COUNT(*) + 0"),
        QUERY.replace("AND u.is_test=0", ""),
        QUERY,
    )
    stats = aggregate([row], [[0]])
    assert row["first"] == "correct" and row["correct"] and not row["rescued"]
    assert stats["blocked_correct"] == 1 and stats["silent_events"] == 1
    assert stats["lost_obligation_events"] == 1 and stats["semantic_rejections"] == 2
    assert stats["after_retry_correct"] == 1 and stats["eligible"] == 0


@pytest.mark.parametrize(
    ("candidate", "kind"),
    [
        ("SELECT COUNT(phone) FROM users", "denied"),
        ("not a query", "invalid"),
        ("SELECT paid_amount FROM orders WHERE paid_amount < 0", "empty"),
    ],
)
def test_non_answers_not_counted_as_silent_blocks(agent, candidate, kind):
    _, run, _ = synthetic(agent, QUESTION, "baseline", candidate)
    assert run["first"] == kind and len(run["calls"]) == 1
    assert not run["evaluations"][0]["silent_block"] and not run["correct"]


def test_remaining_controls_cannot_change_a_saved_prompt_or_telemetry(agent):
    item, row, expected = synthetic(agent, QUESTION, "full", QUERY)
    for key in ["status", "attempts", "calls", "values", "extra_response"]:
        copy = deepcopy(row)
        if key == "calls":
            copy["calls"][0]["request"]["messages"][-1]["content"] = "{}"
        elif key == "extra_response":
            copy["calls"].append(copy["calls"][0])
        elif key == "status":
            copy[key] = "error"
        else:
            copy[key] = []
        with pytest.raises(ValueError):
            replay_trial(agent.warehouse, item, "full", copy, expected)
    copy = deepcopy(row)
    copy["attempts"][0]["probe_ms"] += 1
    with pytest.raises(ValueError):
        validate_telemetry(copy)


def test_sequence_rejects_reused_requests_or_prompt_asymmetry(agent):
    start = "2026-01-01T01:00:00+00:00"
    runtime = {"gpu_lease": {"acquired_utc": start, "released_utc": start}, "build": "fixture"}
    arms = {}
    for n, arm in enumerate(ARMS, 1):
        _, r, _ = synthetic(agent, QUESTION, arm, QUERY)
        call = r["calls"][0]
        call.update(start_utc=start, end_utc=start, sequence=n)
        call["response"].update(
            id=str(n),
            system_fingerprint="fixture",
            timings=dict(cache_n=0, prompt_n=1, predicted_n=1, prompt_ms=1, predicted_ms=1),
        )
        arms[arm] = r
    archive = {"runtime": runtime, "cases": [{"id": "fixture", "arms": arms, "order": list(ARMS)}]}
    assert validate_sequence(archive) == 3
    arms["ast"]["calls"][0]["response"]["id"] = "1"
    with pytest.raises(ValueError):
        validate_sequence(archive)
    arms["ast"]["calls"][0]["response"]["id"] = "2"
    arms["full"]["calls"][0]["request"]["temperature"] = 1
    with pytest.raises(ValueError):
        validate_sequence(archive)


def test_only_context_from_setup_is_inherited(agent):
    q = Question("unit-follow", "blind", "followup", "再按渠道呢？", ("2024 Q2 华东支付订单数",))
    x = prepare(agent, q)
    assert x.contract.inherited and x.contract.dimension == "渠道"
    assert x.contract.start == "2024-04-01"
    assert "华东" in x.resolved and x.resolved != q.question
    assert not hasattr(x, "expected")
    with pytest.raises(ValueError):
        prepare(agent, q)


def test_rotation_and_paired_statistics_use_same_question_index():
    for offset in (0, 15):
        for p in range(3):
            assert Counter(order(i)[p] for i in range(offset, offset + 15)) == dict.fromkeys(
                ARMS, 5
            )

    def case(i, a, b):
        return {
            "id": str(i),
            "arms": {
                "a": {"correct": a, "wall_ms": 1000 + i},
                "b": {"correct": b, "wall_ms": 1002 + i},
            },
        }

    rows = [case(1, False, True), case(2, True, False), case(3, True, True)]
    result = paired(rows, "a", "b", resamples(3, 1, 1000))
    assert result["wins"] == ["1"] and result["losses"] == ["2"]
    assert result["delta_pp"] == 0 and result["mcnemar_p"] == 1.0
    assert result["wall_ci95_ms"] == [2, 2]
    assert result["ci95_pp"][0] < 0 < result["ci95_pp"][1]
    assert exact_mcnemar(0, 0) == 1 and exact_mcnemar(8, 0) == 2 / 256
    assert exact_mcnemar(1, 5) == exact_mcnemar(5, 1) == 14 / 64
    tests = [{"mcnemar_p": x} for x in [0.4, 0.01, 0.012, 0.3]]
    holm(tests)
    assert [x["holm_p"] for x in tests] == [0.6, 0.04, 0.04, 0.6]
    with pytest.raises(ValueError):
        summary([])
