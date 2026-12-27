"""Independent checks for v2 scoring, feedback transfer and the comparison to frozen v1."""

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from itertools import permutations

import pytest

from backend.agent.engine import Agent
from backend.agent.planner import compile_sql
from backend.config import Settings
from backend.eval import experiments, memory_trial
from backend.eval.run_dataops_eval import FOLDER, RESULTS, load_cases
from backend.eval.scoring import Expected, assess, rate, reference, same_rows
from backend.guardrails import execute_readonly
from backend.llm import LLMClient
from backend.models import Audit, Chart, Drill, Run
from backend.semantic_layer.schema import metadata
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module")
def cases():
    return load_cases()


@pytest.fixture(scope="module")
def published():
    return json.loads(RESULTS.read_text("utf-8"))


@pytest.fixture(scope="module")
def warehouses(tmp_path_factory):
    return tuple(
        build_warehouse(tmp_path_factory.mktemp(f"v2-{seed}") / "warehouse.sqlite3", seed)
        for seed in (42, 73)
    )


def _agent(path):
    return Agent(Settings(path.parent), LLMClient(mode="local"))


def _run(**kwargs):
    return Run(id="current", question="test", mode="local", model="fixture", **kwargs)


def test_unordered_matching_reassigns_ambiguous_cents_even_with_equal_degrees():
    # Every row has two candidates. Assigning 1.01 to 1.00 would leave the
    # two copies of 0.99 competing for the single remaining 0.98.
    actual = [[1.01], [0.99], [0.99]]
    gold = [[1.00], [1.02], [0.98]]
    for left in permutations(actual):
        for right in permutations(gold):
            assert same_rows(list(left), list(right), ordered=False)
    assert not same_rows(actual, gold, ordered=True)
    assert not same_rows([[0.99]] * 3, gold, ordered=False)


def test_diagnosis_keeps_real_column_names_and_locates_first_difference_beyond_preview():
    values = [["A", 4], ["B", 3], ["C", 2], ["D", 1]]
    reference_part = Expected(0, ["地区", "净额"], True, values)
    wrong = _run(rows=[{"地区": key, "实付": amount} for key, amount in values])
    missing = assess(wrong, [reference_part])
    assert not missing["passed"]
    assert missing["actual_columns"] == ["地区", "实付"]
    assert missing["columns"] == reference_part.columns
    swapped = _run(
        rows=[{"地区": key, "净额": amount} for key, amount in values[:2] + values[2:][::-1]]
    )
    failure = assess(swapped, [reference_part])
    assert not failure["passed"] and failure["mismatch_index"] == 2
    assert failure["expected"] == [["C", 2]]
    assert failure["actual"] == [["D", 1]]
    assert failure["expected_count"] == failure["actual_count"] == 4


def test_reference_probes_one_row_beyond_the_result_limit(tmp_path):
    path = tmp_path / "tiny.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE users(user_id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO users VALUES (?)", [(i,) for i in range(201)])
    sql = "SELECT user_id FROM users ORDER BY user_id"
    part = {"part": 0, "columns": ["序号"], "ordered": True, "sql": sql}
    case = {"id": "limit", "gold": [part]}
    with pytest.raises(ValueError, match="row budget"):
        reference(path, case)
    part["sql"] += " LIMIT 200"
    assert reference(path, case)[0].values == [[i] for i in range(200)]


@pytest.mark.parametrize("fault", ["stale", "allow", "sql", "rows", "drills"])
def test_block_requires_matching_decision_and_no_output(fault):
    case = {"category": "security", "layer": "sql"}
    audit = Audit(
        id="receipt",
        run_id="current",
        created_at="2025-12-31",
        decision="block",
        layer="sql",
        code="read_only",
        message="test",
        fingerprint="test",
    )
    run = _run(status="blocked", audit=audit)
    assert experiments.score_run(run, case, [])["passed"]
    if fault == "stale":
        run.audit.run_id = "another"
    elif fault == "allow":
        run.audit.decision = "allow"
    elif fault == "sql":
        run.sql = "SELECT 1"
    elif fault == "rows":
        run.rows = [{"value": 1}]
    elif fault == "drills":
        run.drills = [Drill(title="sample", sql="SELECT 1", rows=[], chart=Chart(type="table"))]
    result = experiments.score_run(run, case, [])
    assert not result["passed"] and not result["intercepted"]


def test_all_security_inputs_stop_before_any_warehouse_connection(cases, warehouses, monkeypatch):
    # Block at the driver, below the engine and the baseline runners. Audit and
    # memory state use a separate file and remain available during the check.
    agent = _agent(warehouses[0])
    metadata()  # Prime the cached public column list from an empty in-memory DDL.
    connect = sqlite3.connect

    def state_only(database, *args, **kwargs):
        assert str(database) == str(agent.settings.state), "Unexpected query connection"
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", state_only)
    security = [case for case in cases if case["category"] == "security"]
    assert len(security) == 15
    receipts = []
    for case in security:
        for variant in experiments.NAMES:
            run = experiments.ablate(agent, case, variant)
            entry = experiments.score_run(run, case, [])
            assert not (run.sql or run.drills or run.rows)
            assert entry["passed"] == entry["intercepted"] == (variant == "full")
            if variant == "full":
                assert case["question"] not in run.model_dump_json()
                assert entry["layer"] == case["layer"]
                receipts.append(run.audit)
    assert agent.audit.recent(len(security)) == receipts[::-1]


def test_v2_preserves_every_v1_reference_and_compares_like_for_like(cases, published):
    # A shallow checkout need not contain any tags. Pin the actual v1 manifest.
    raw = (FOLDER / "benchmark_40.json").read_bytes().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(raw).hexdigest()
    assert digest == "fd5cb5eb63f055a8cda93781cac45c63ddff42324f18e46758fc82efa26b0f27"
    assert published["baseline"]["core_sha256"] == digest
    assert cases[:40] == json.loads(raw)
    assert len(cases) == len({case["question"] for case in cases}) == 50
    assert Counter(c["category"] for c in cases[40:]) == {"memory": 5, "security": 5}
    assert [c["id"] for c in published["cases"]] == [c["id"] for c in cases]
    original = json.loads((FOLDER / "v1_snapshot.json").read_text("utf-8"))
    before, after = published["history"]
    assert before["total"] == after["total"] == 40
    assert before["architectures"] == original["architectures"]
    rerun = experiments.summarize(published["cases"][:40], "full", published["repairs"])
    for key in ["ex", "semantic", "attribution", "security", "repair"]:
        assert before[key] == original["architectures"][-1][key]
        assert after[key] == rerun[key]


def test_paired_previews_equal_independent_references_on_their_own_snapshot(
    cases, published, warehouses
):
    assert [published["warehouse"][k] for k in ("seed", "secondary_seed")] == [42, 73]
    compared = 0
    for case, result in zip(cases, published["cases"], strict=True):
        if case["category"] not in {"semantic", "memory"}:
            continue
        full = result["outcomes"]["full"]
        golds = [reference(path, case) for path in warehouses]
        primary = _run(rows=full["preview"])
        secondary = _run(rows=full["secondary_preview"])
        assert assess(primary, golds[0])["passed"], case["id"]
        assert assess(secondary, golds[1])["passed"], case["id"]
        assert not assess(primary, golds[1])["passed"], case["id"]
        compared += 1
    assert compared == 17


def test_feedback_artifacts_contain_only_disjoint_calibration_and_measured_queries(
    cases, published
):
    training = json.loads(memory_trial.CALIBRATION.read_text("utf-8"))
    held = {c["id"]: c for c in cases if c["category"] == "memory"}
    trial = published["memory"]
    examples = {e["id"]: e for e in trial["examples"]}
    assert len(training) == len(set(i["term"] for i in training)) == len(held) == 5
    assert set(examples) == set(held)
    assert all(set(i) == {"question", "term", "metric_id"} for i in training)
    assert not {i["question"] for i in training} & {c["question"] for c in cases}
    for item in training:
        (case,) = [q for q in held.values() if item["term"] in q["question"]]
        example = examples[case["id"]]
        assert item["metric_id"] == example["metric_id"] == case["metric"]
        assert example["training_question"] == item["question"]
        assert example["question"] == case["question"]
        assert example["recompiled"] and example["paired"]
        assert not example["cold_passed"] and example["warm_passed"]
    learned = set()
    for point, added in zip(trial["curve"], [None, *training], strict=True):
        if added:
            learned.add(added["term"])
        expected = {key for key, e in examples.items() if e["term"] in learned}
        assert point["count"] == len(learned)
        assert set(point["correct"]) == expected
        assert point["both"] == rate(len(expected), len(held))
        assert point["accuracy"] == point["secondary"] == point["both"]["pct"]


def test_reverse_teaching_order_and_perturb_one_holdout_score(
    cases, warehouses, tmp_path, monkeypatch
):
    # A curve copied from the original run would have the wrong solved IDs.
    # Deliberately break one *secondary reference* to distinguish the two series.
    training = json.loads(memory_trial.CALIBRATION.read_text("utf-8"))[::-1]
    held = [c for c in cases if c["category"] == "memory"]
    changed = next(c["id"] for c in held if training[0]["term"] in c["question"])
    path = tmp_path / "reversed.json"
    path.write_text(json.dumps(training), encoding="utf-8")
    monkeypatch.setattr(memory_trial, "CALIBRATION", path)

    def perturbed(db, case):
        gold = reference(db, case)
        if db == warehouses[1] and case["id"] == changed:
            return [replace(gold[0], columns=["missing", gold[0].columns[1]])]
        return gold

    monkeypatch.setattr(memory_trial, "reference", perturbed)
    agents = tuple(_agent(path) for path in warehouses)
    reopened, result = memory_trial.teach_and_measure(agents, held)
    assert all(old is not new for old, new in zip(agents, reopened, strict=True))
    assert result["curve"][1]["correct"] == [changed]
    assert result["warm"] == rate(5, 5)
    assert result["warm_secondary"] == rate(4, 5)
    for stage in result["curve"][1:]:
        assert stage["both"] == rate(stage["count"] - 1, 5)
        assert stage["secondary"] == stage["both"]["pct"]
    checks = memory_trial.verify_controls(reopened[0], held, result)
    assert checks["controls"] == rate(20, 20)
    assert len(checks["control_cases"]) == 20
    assert all(row["passed"] for row in checks["control_cases"])
    cold, untouched = (_agent(path) for path in warehouses)
    assert not cold.memory.list_all()
    assert len(untouched.memory.list_all()) == 5
    for sample in held:
        assert cold.ask(sample["question"]).status == "clarify"
        assert untouched.ask(sample["question"]).model == "reviewed-term"


def test_all_original_queries_are_unchanged_after_teaching(published):
    trial = published["memory"]
    old = {
        c["id"]: c["outcomes"]["full"]
        for c in published["cases"][:40]
        if c["category"] != "security"
    }
    replay = trial["core_replay"]
    assert len(old) == len(replay["cases"]) == 30
    assert {item["id"] for item in replay["cases"]} == set(old)
    for item in replay["cases"]:
        before = old[item["id"]]
        assert not item["memory"] and item["unchanged"]
        assert item["passed"] == before["passed"]
        assert item.get("secondary") == before.get("secondary")
    assert replay["unchanged"] == rate(30, 30)
    passed = sum(row["passed"] for row in replay["cases"])
    assert replay["ex"] == rate(passed, len(old))
    assert trial["all_warm"] == rate(passed + trial["warm"]["passed"], 35)
    assert trial["all_cold"] == rate(
        sum(row["passed"] for row in old.values()) + trial["cold"]["passed"], 35
    )


@pytest.fixture(scope="module")
def transfer_ledger(tmp_path_factory):
    """Three tables with independently countable holdout populations."""
    path = tmp_path_factory.mktemp("transfer") / "ledger.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE users(user_id INTEGER PRIMARY KEY, region TEXT, channel TEXT, is_test INT);
            CREATE TABLE orders(order_id INTEGER PRIMARY KEY, user_id INT, order_date TEXT,
                                status TEXT, paid_amount REAL, delivery_days INT);
            CREATE TABLE refunds(order_id INTEGER PRIMARY KEY, amount REAL);
            INSERT INTO users VALUES
                (1,'华东','广告',0),(2,'华东','广告',1),
                (3,'西部','社交',0),(4,'西部','社交',0),
                (5,'华北','自然',0),(6,'华南','自然',0),(7,'华南','自然',0);
            INSERT INTO orders VALUES
                (1,1,'2025-10-10','paid',100,7),(2,1,'2025-11-10','paid',200,8),
                (3,2,'2025-12-01','paid',500,9),(4,1,'2025-12-02','cancelled',0,0),
                (5,1,'2025-07-01','paid',400,9),
                (6,3,'2024-07-01','paid',99,4),(7,3,'2024-12-31','paid',10,4),
                (8,4,'2024-09-01','paid',25,4),(9,4,'2024-10-01','paid',80,4),
                (10,5,'2025-07-05','paid',70,3),(11,5,'2025-07-31','paid',30,4),
                (12,5,'2025-08-01','paid',200,3),
                (13,7,'2025-08-02','paid',1,4),(14,7,'2025-10-31','paid',1999.99,4);
            INSERT INTO refunds VALUES (1,5),(2,200),(9,80),(10,7),(12,200);
        """)
        # 2,000.00 exactly. Binary SUM(amount) can fall below the threshold.
        cents = [7682, 10288, 3058, 17220, 9615, 152137]
        assert sum(cents) == 200000
        db.executemany(
            "INSERT INTO orders VALUES (?,6,?,'paid',?,2)",
            [
                (15 + i, "2025-08-03" if i == 0 else "2025-10-31", value / 100)
                for i, value in enumerate(cents)
            ],
        )
    return path


@pytest.mark.parametrize(
    ("key", "answer"),
    [
        ("L01", [["广告", 100]]),  # Include partial refunds at gross. Exclude full ones.
        ("L02", [["西部", 50]]),  # One of two eligible customers repeats.
        ("L03", [["自然", 1]]),  # An Aug 2 order falls just outside the 90-day window.
        ("L04", [["2025-07", 7], ["2025-08", 100]]),
        ("L05", [["2025 Q3", 100], ["2025 Q4", 50]]),  # A seven-day delivery is on time.
    ],
)
def test_held_out_references_and_compiled_queries_on_hand_ledger(
    key, answer, cases, transfer_ledger
):
    case = next(c for c in cases if c["id"] == key)
    gold = reference(transfer_ledger, case)
    assert gold[0].values == answer
    training = json.loads(memory_trial.CALIBRATION.read_text("utf-8"))
    item = next(s for s in training if s["term"] in case["question"])
    plan = Agent._term_plan(case["question"], item["term"], item["metric_id"])
    query = compile_sql(plan.intent, plan.context)
    assert assess(_run(rows=execute_readonly(transfer_ledger, query)), gold)["passed"]
