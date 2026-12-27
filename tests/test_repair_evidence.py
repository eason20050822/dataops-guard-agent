"""Verify the demonstration against live plans and a separate order-level control."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from backend.agent.healing import template_rewriter
from backend.eval import repair_trial
from backend.eval.experiments import repair_probes
from backend.guardrails import execute_readonly, guard_sql
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory):
    root = tmp_path_factory.mktemp("recovery")
    return {seed: build_warehouse(root / f"{seed}.db", seed) for seed in (42, 73)}


@pytest.fixture(scope="module")
def published():
    path = Path(__file__).resolve().parents[1] / "backend/eval/results.json"
    return json.loads(path.read_text("utf8"))["repairs"]


def test_two_snapshots_reproduce_the_report_and_public_sql(snapshots, published):
    assert repair_probes(snapshots[42], snapshots[73]) == published
    assert [r["id"] for r in published] == ["H01", "H02", "H03", "H04", "H05"]
    for item in published:
        trace = item["trace"]
        assert trace["question"] == repair_trial.QUESTION
        assert trace["before"] in trace["fault_sql"] and trace["after"] in trace["generated_sql"]
        assert trace["fault_sql"].replace(trace["before"], trace["after"]) == trace["generated_sql"]
        assert guard_sql(trace["generated_sql"]) == trace["approved_sql"]
        assert trace["approved_sql"].endswith("LIMIT 200")
        assert len(trace["repairs"]) == item["full"]["attempts"] == 1
        assert trace["repairs"][0]["reason"] == item["full"]["detail"]
        assert item["full"]["passed"] and trace["repairs"][0]["succeeded"]
        assert all(not item[k]["attempts"] and not item[k]["passed"] for k in ("direct", "schema"))
        assert [s["seed"] for s in trace["samples"]] == [42, 73]
        assert trace["samples"][0]["expected"] != trace["samples"][1]["expected"]
        for sample in trace["samples"]:
            path = snapshots[sample["seed"]]
            assert sample["attempts"] == 1 and sample["passed"]
            assert sample["actual"] == execute_readonly(path, trace["approved_sql"])
            assert sample["expected"] == execute_readonly(path, trace["reference_sql"])
            assert sample["expected"] == sample["actual"]


@pytest.mark.parametrize("seed", [42, 73])
def test_full_refunds_are_removed_and_partial_refunds_keep_gross_paid_amount(
    snapshots, published, seed
):
    # Use the complete synthetic order ledger, no compiler, report helper or SQL aggregate.
    with closing(sqlite3.connect(f"{snapshots[seed].as_uri()}?mode=ro", uri=True)) as db:
        eligible = {
            r[0] for r in db.execute("SELECT user_id FROM users WHERE region='华东' AND is_test=0")
        }
        refunded = dict(db.execute("SELECT order_id,amount FROM refunds"))
        totals = {}
        kept = excluded = 0
        for oid, buyer, day, status, amount in db.execute(
            "SELECT order_id, user_id, order_date, status, paid_amount FROM orders"
        ):
            if buyer not in eligible or status != "paid" or not "2025-10" <= day[:7] <= "2025-12":
                continue
            if refunded.get(oid, 0) >= amount:
                excluded += 1
                continue
            kept += oid in refunded
            totals[day[:7]] = totals.get(day[:7], Decimal(0)) + Decimal(str(amount))
    assert kept and excluded and len(totals) == 3
    actual = next(s for s in published[0]["trace"]["samples"] if s["seed"] == seed)["actual"]
    assert [(r["月份"], Decimal(str(r["有效GMV"]))) for r in actual] == sorted(totals.items())


def test_foreign_query_or_an_ineffective_fault_cannot_be_credited(snapshots, published):
    trace = published[0]["trace"]
    with pytest.raises(ValueError, match="without a repair"):
        repair_trial._trial(snapshots[42], trace["generated_sql"], None)
    with pytest.raises(ValueError, match="Fault point"):
        repair_trial.FAULTS[0].inject("SELECT 1")
    with pytest.raises(ValueError, match="Fault point"):
        repair_trial.FAULTS[0].inject(trace["fault_sql"])
    no_rows = repair_trial._trial(snapshots[42], published[2]["trace"]["fault_sql"], None)
    assert no_rows.detail == "结果为空" and not no_rows.passed([])


def test_a_wrong_but_executable_rewrite_does_not_pass(snapshots, published):
    trace = published[2]["trace"]

    def wrong_scope():
        return trace["generated_sql"].replace("华东", "华南")

    result = repair_trial._trial(snapshots[42], trace["fault_sql"], template_rewriter(wrong_scope))
    assert result.repairs and result.rows
    assert not result.passed(trace["samples"][0]["expected"])
    damaged = [dict(r) for r in result.rows]
    damaged[0]["有效GMV"] += 0.01
    assert not result.passed(damaged)
    assert not result.passed(result.rows[::-1])
    assert not result.passed(result.rows[:-1])


def test_reference_failure_invalidates_the_run(snapshots, monkeypatch):
    monkeypatch.setattr(repair_trial, "REFERENCE", "SELECT 1")
    with pytest.raises(ValueError, match="disagree"):
        repair_probes(snapshots[42])


def test_incorrect_plan_on_only_the_second_seed_invalidates_the_probe(snapshots, monkeypatch):
    original = repair_trial._trial

    def imperfect(path, sql, rewrite):
        if path == snapshots[73] and rewrite:
            return original(path, sql, template_rewriter(lambda: "SELECT 1 AS x"))
        return original(path, sql, rewrite)

    monkeypatch.setattr(repair_trial, "_trial", imperfect)
    probes = repair_probes(snapshots[42], snapshots[73])
    for probe in probes:
        assert not probe["full"]["passed"]
        assert [s["passed"] for s in probe["trace"]["samples"]] == [True, False]
