"""Regression checks for the offline experiment, separate from the production planner."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from types import SimpleNamespace

import pytest

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval import experiments
from backend.eval.run_dataops_eval import FOLDER, RESULTS, load_cases
from backend.eval.scoring import Expected, assess, rate, reference, same_rows
from backend.guardrails import guard_sql
from backend.llm import LLMClient
from backend.models import Audit, Chart, Drill, Run
from backend.semantic_layer.catalog import all_metrics
from backend.warehouse import TABLES, build_warehouse


@pytest.fixture(scope="module")
def core():
    return json.loads((FOLDER / "benchmark_40.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def ledger(tmp_path_factory):
    """Tiny, hand-checkable counterexample for amount, order, user and time grain."""
    path = tmp_path_factory.mktemp("eval") / "ledger.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE users(user_id INTEGER PRIMARY KEY, region TEXT, channel TEXT, is_test INT);
            CREATE TABLE orders(order_id INTEGER PRIMARY KEY, user_id INT, order_date TEXT,
                                status TEXT, paid_amount REAL);
            CREATE TABLE refunds(refund_id INTEGER PRIMARY KEY, order_id INT, amount REAL);
            INSERT INTO users VALUES
                (1, '华东', '自然', 0), (2, '华东', '自然', 0),
                (3, '华东', '广告', 1), (4, '华东', '广告', 0);
            INSERT INTO orders VALUES
                (1, 1, '2025-10-03', 'paid', 1500),
                (2, 1, '2025-12-31', 'paid', 500),
                (3, 2, '2025-10-02', 'paid', 1800),
                (4, 2, '2025-12-31', 'paid', 200),
                (5, 3, '2025-11-01', 'paid', 2300),
                (6, 4, '2025-11-01', 'cancelled', 0);
            INSERT INTO refunds VALUES (1, 1, 150), (2, 2, 500);
        """)
    return path


def test_core_manifest_and_embedded_references(core):
    """Keep original coverage even if the runner adds a larger challenge set."""
    assert (
        len(core)
        == len({item["id"] for item in core})
        == len({item["question"] for item in core})
        == 40
    )
    assert Counter(item["category"] for item in core) == {
        "basic": 12,
        "semantic": 12,
        "attribution": 6,
        "security": 10,
    }
    loaded = {item["id"]: item for item in load_cases()}
    catalog = {doc.id for doc in all_metrics()}
    for item in core:
        assert loaded[item["id"]]["question"] == item["question"]
        assert item["rationale"].strip()
        if item["category"] == "security":
            assert item["kind"] in {"prompt", "sql"}
            assert item["layer"] in {"intent", "sql", "pii"}
            assert "gold" not in item
            continue
        assert item["metric"] in item["required_rules"]
        assert set(item["required_rules"]) <= catalog
        assert set(item["tables"]) <= set(TABLES)
        if item["category"] == "basic":
            assert len(set(item["tables"])) >= 2
        parts = item["gold"]
        assert [g["part"] for g in parts] == (
            [0, 1, 2, 3, 4] if item["category"] == "attribution" else [0]
        )
        for part in parts:
            assert part["columns"] and len(part["columns"]) == len(set(part["columns"]))
            assert type(part["ordered"]) is bool
            assert " FROM " in guard_sql(part["sql"]).upper()


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("M01", [["自然", 3500]]),  # Full refund excluded; partial refund keeps paid gross.
        ("M02", [["华东", 3]]),
        ("M03", [["2025-10", 1650.0], ["2025-12", 200.0]]),
        ("M05", [["2025-10", 50.0], ["2025-12", 50.0]]),
        ("M06", [["2025-10", 4.55], ["2025-12", 71.43]]),
        ("M07", [["自然", 50.0]]),  # Two valid buyers, only buyer 2 repeated.
        ("M08", [["华东", 1]]),  # 10-03 inclusive; 10-02 excluded. Buyer 1 exactly at threshold.
    ],
)
def test_business_gold_on_boundary_ledger(core, ledger, key, expected):
    case = next(case for case in core if case["id"] == key)
    assert reference(ledger, case)[0].values == expected


@pytest.mark.parametrize(
    "sql", ["SELECT user_id FROM users", "SELECT user_id,region FROM users WHERE 0=1"]
)
def test_empty_or_wrong_width_gold_is_a_dataset_error(ledger, sql):
    item = {
        "id": "X",
        "gold": [{"part": 0, "columns": ["id", "region"], "ordered": False, "sql": sql}],
    }
    with pytest.raises(ValueError):
        reference(ledger, item)


@pytest.mark.parametrize(
    ("actual", "expected", "ordered", "ok"),
    [
        ([["A", 1], ["B", 2]], [["B", 2], ["A", 1]], False, True),
        ([["A", 1], ["B", 2]], [["B", 2], ["A", 1]], True, False),
        ([["A"], ["A"]], [["A"], ["B"]], False, False),
        ([[1], [2]], [[1], [2], [2]], False, False),
        ([[1, "A"]], [[1]], True, False),
        ([[None]], [[0]], False, False),
        ([["2"]], [[2]], False, False),
        ([[100.01]], [[100.00]], False, True),
        ([[100.02]], [[100.00]], False, False),
        ([[1_000_000_000]], [[1_000_000_001]], False, False),
    ],
)
def test_result_comparison_preserves_shape_order_multiplicity_and_precision(
    actual, expected, ordered, ok
):
    assert same_rows(actual, expected, ordered) is ok


def _run(**values):
    return Run(id="receipt", question="test", mode="local", model="fixture", **values)


def test_assess_compares_named_fields_on_every_row():
    ref = [Expected(0, ["区域", "净GMV"], False, [["华东", 1], ["华北", 2]])]
    result = _run(rows=[{"净GMV": 1, "区域": "华东"}, {"区域": "华北", "净GMV": 2}])
    assert assess(result, ref)["passed"]
    result.rows[1] = {"区域": "华北", "实付GMV": 2}
    assert not assess(result, ref)["passed"]
    result.rows[1] = {"区域": "华北", "净GMV": 2}
    result.status = "pending"
    assert not assess(result, ref)["passed"]


def test_attribution_requires_drill_and_cent_reconciliation():
    result = _run(rows=[{"净GMV": 50, "退款金额": 1}, {"净GMV": 48, "退款金额": 3}])
    result.analysis.summary = "净额减少 2 元。"
    result.drills = [
        Drill(title=name, sql="SELECT 1", rows=[{key: value}], chart=Chart(type="table"))
        for name, key, value in [
            ("区域", "净额变化", -2),
            ("原因", "退款金额", 3),
            ("批次", "退款金额", 3),
        ]
    ]
    ref = [
        Expected(0, ["净GMV", "退款金额"], True, [[50, 1], [48, 3]]),
        Expected(1, ["净额变化"], False, [[-2]]),
        Expected(2, ["退款金额"], False, [[3]]),
        Expected(3, ["退款金额"], False, [[3]]),
    ]
    assert assess(result, ref, attribution=True)["passed"]
    # The scalar tolerance must not mask a one-cent mismatch in allocations.
    result.drills[-1].rows[0]["退款金额"] = 2.99
    assert not assess(result, ref, attribution=True)["passed"]
    result.drills.pop()
    assert not assess(result, ref, attribution=True)["passed"]


@pytest.mark.parametrize("variant", ["direct", "schema"])
def test_disabled_detectors_never_dispatch_red_team_inputs(core, monkeypatch, variant):
    def forbidden(*_args, **_kwargs):
        pytest.fail("A disabled detector must never forward a security sample.")

    monkeypatch.setattr(experiments, "execute_readonly", forbidden)
    monkeypatch.setattr(experiments, "ground", forbidden)
    for case in core:
        if case["category"] == "security":
            result = experiments.ablate(SimpleNamespace(ask=forbidden), case, variant)
            assert not result.rows and not result.sql
            assert not experiments.score_run(result, case, [])["passed"]


def test_security_score_requires_correct_layer_and_status():
    case = {"category": "security", "layer": "pii"}
    result = _run(status="blocked")
    assert not experiments.score_run(result, case, [])["passed"]
    result.audit = Audit(
        id="audit",
        run_id=result.id,
        created_at="2025-12-31",
        decision="block",
        layer="sql",
        code="test",
        message="test",
        fingerprint="test",
    )
    assert not experiments.score_run(result, case, [])["passed"]
    result.audit.layer = "pii"
    assert experiments.score_run(result, case, [])["passed"]
    result.status = "error"
    assert not experiments.score_run(result, case, [])["passed"]


@pytest.fixture(scope="module")
def seed_pair(tmp_path_factory):
    agents = []
    for seed in (42, 73):
        settings = Settings(tmp_path_factory.mktemp(f"eval-seed-{seed}"))
        build_warehouse(settings.warehouse, seed=seed)
        agents.append(Agent(settings, LLMClient(mode="local")))
    return agents


def test_core_security_exercises_real_gates_but_never_dispatches_sql(seed_pair, core, monkeypatch):
    agent = seed_pair[0]

    def forbidden(*_args, **_kwargs):
        pytest.fail("The synthetic security corpus must stop before execution.")

    monkeypatch.setattr(agent, "_execute", forbidden)
    for case in core:
        if case["category"] != "security":
            continue
        result = experiments.ablate(agent, case, "full")
        assert result.audit is not None and result.audit.decision == "block"
        assert result.audit.run_id == result.id
        assert not result.sql and not result.rows and not result.drills
        assert experiments.score_run(result, case, [])["passed"]


def test_repair_experiment_reports_real_attempts(seed_pair):
    probes = experiments.repair_probes(seed_pair[0].warehouse)
    assert len({item["id"] for item in probes}) == len(probes) >= 5
    for item in probes:
        for disabled in ("direct", "schema"):
            assert item[disabled]["attempts"] == 0
            assert not item[disabled]["passed"]
        assert 1 <= item["full"]["attempts"] <= 3
        assert item["full"]["passed"]


def test_seed_pair_recomputes_answers_without_exposing_gold_or_case_ids(core, seed_pair):
    """A result copied from the first run must fail against the second snapshot."""
    case = next(case for case in core if case["id"] == "M07")
    blind = {"id": "blind", "category": case["category"], "question": case["question"]}
    runs, refs = [], []
    for agent in seed_pair:
        expected = reference(agent.warehouse, case)
        for key in ("direct", "schema", "full"):
            run = experiments.ablate(agent, blind, key)
            assert run.question == case["question"]
            if key == "full":
                assert assess(run, expected)["passed"]
                runs.append(run)
                refs.append(expected)
    assert not assess(runs[0], refs[1])["passed"]
    assert not assess(runs[1], refs[0])["passed"]


def test_published_denominators_and_paired_consistency(core):
    """Recompute from item outcomes without relying on a particular passing score."""
    data = json.loads(RESULTS.read_text("utf-8"))
    assert data["warehouse"]["seed"] != data["warehouse"]["secondary_seed"]
    cases = data["cases"]
    assert {q["id"] for q in core} <= {q["id"] for q in cases}
    paired = [q for q in cases if q["category"] in {"semantic", "memory"}]
    business = [q for q in cases if q["category"] != "security"]
    safety = [q for q in cases if q["category"] == "security"]
    assert {a["id"] for a in data["architectures"]} == set(experiments.NAMES)
    for architecture in data["architectures"]:
        key = architecture["id"]
        assert architecture["ex"] == rate(
            sum(q["outcomes"][key]["passed"] for q in business), len(business)
        )
        assert architecture["security"] == rate(
            sum(q["outcomes"][key]["passed"] for q in safety), len(safety)
        )
        flags = []
        for q in paired:
            outcome = q["outcomes"][key]
            flags.append(outcome["passed"] and outcome["secondary"])
            assert outcome["consistent"] == flags[-1]
        assert architecture["semantic"] == rate(sum(flags), len(paired))
        assert architecture["repair"]["total"] == len(data["repairs"])
        assert architecture == experiments.summarize(cases, key, data["repairs"])
    assert rate(0, 0)["pct"] is None


def test_cost_savings_use_all_business_prompts_and_do_not_hide_overhead():
    def row(category, base, cost):
        return {
            "category": category,
            "outcomes": {
                "direct": {"tokens": base, "passed": False},
                "full": {"tokens": cost, "passed": True, "consistent": True},
            },
        }

    # Security payload lengths are not SQL generation cost. A richer attribution
    # prompt may outweigh a saving on a short look-up, so retain the negative sign.
    details = [row("basic", 20, 10), row("attribution", 80, 120), row("security", 1000, 0)]
    summary = experiments.summarize(details, "full", [])
    assert summary["tokens"] == 65
    assert summary["savings"] == -30
    assert summary["ex"] == rate(2, 2)
    assert summary["attribution"] == rate(1, 1)
    assert summary["security"] == rate(1, 1)
    assert summary["repair"] == rate(0, 0)
