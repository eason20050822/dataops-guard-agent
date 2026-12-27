"""Fast checks for the field corpus, independent calculation and report audit.

The 60 real agent calls run separately via python -m backend.eval.field_regression --check.
"""

import json
import os
import sqlite3
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from backend.eval import field_reference as reference
from backend.eval import field_regression as field
from backend.models import Analysis, Indicator, Run
from backend.warehouse import ensure_warehouse


def test_frozen_questions_and_baseline_have_no_session_metadata():
    questions, baseline = field.frozen_inputs()
    assert len(set(questions)) == len(baseline) == 60
    assert sha256(field.QUESTIONS.read_bytes()).hexdigest() == field.QUESTIONS_SHA256
    assert sha256(field.BASELINE.read_bytes()).hexdigest() == field.BASELINE_SHA256
    assert all(
        set(r) <= {"number", "status", "verdict", "metric", "actual", "message"} for r in baseline
    )
    # Only the historical split is fixed. The current split must come from actual runs.
    assert Counter(row["verdict"] for row in baseline) == {
        "matched": 25,
        "clarify": 24,
        "mismatch": 8,
        "scope_risk": 3,
    }


@pytest.mark.parametrize("name", ["QUESTIONS", "BASELINE"])
def test_read_raw_input_bytes_and_detect_drift(monkeypatch, tmp_path, name):
    path = getattr(field, name)
    altered = tmp_path / path.name
    altered.write_bytes(path.read_bytes() + b"\n")
    monkeypatch.setattr(field, name, altered)
    with pytest.raises(ValueError, match="摘要"):
        field.frozen_inputs()


def test_ordinary_groups_can_move_but_duplicates_and_totals_are_not_interchangeable():
    a, b = ["渠道甲", 2], ["渠道乙", 1]
    assert field.judge(28, "completed", [b, a], [a, b]) == "matched"
    assert field.judge(28, "completed", [[3]], [a, b]) == "mismatch"
    assert field.judge(28, "completed", [a, a, b], [a, b]) == "mismatch"
    assert field.judge(28, "completed", [["渠道甲", 1], ["渠道乙", 2]], [a, b]) == "mismatch"
    assert field.judge(28, "clarify", [], [a, b]) == "clarify"


@pytest.mark.parametrize("number", [40, 53, 54, 55, 58, 59])
def test_ranked_and_periodic_results_preserve_order(number):
    rows = [["甲", 100], ["乙", 99]]
    assert field.judge(number, "completed", rows, rows) == "matched"
    assert field.judge(number, "completed", rows[::-1], rows) == "mismatch"


@pytest.mark.parametrize("number", [21, 37, 47])
def test_ambiguous_scope_has_three_separate_possible_outcomes(number):
    assert field.judge(number, "completed", [[5]], [[4]]) == "scope_risk"
    assert field.judge(number, "completed", [[4]], [[4]]) == "matched"
    assert field.judge(number, "clarify", [], [[4]]) == "clarify"


@pytest.mark.parametrize(
    "status,rows",
    [
        ("completed", []),
        ("clarify", [[1]]),
        ("blocked", []),
        ("error", []),
        ("empty", []),
        ("pending", []),
    ],
)
def test_unexpected_failures_and_contradictory_statuses_cannot_inflate_clarifications(status, rows):
    with pytest.raises(ValueError, match="未正常"):
        field.judge(1, status, rows, [[3]])


def test_pair_normalization_reads_measured_delta_and_the_requested_column_only():
    items = [
        Indicator(label="实付GMV", value=10, delta=100),
        Indicator(label="净GMV", value=9, delta=-10),
    ]
    run = Run(
        id="sample",
        mode="local",
        model="fixture",
        question="示例",
        rows=[{"实付GMV": 10, "净GMV": 10}, {"实付GMV": 10, "净GMV": 9}],
        analysis=Analysis(indicators=items),
    )
    assert field.normalize(12, run) == [[10, 9, -10]]
    run.analysis.indicators.pop()
    assert field.normalize(12, run) == [[10, 9, None]]
    run.rows = run.rows[1:]
    assert field.normalize(12, run) == [[10, 9]]


@pytest.mark.parametrize(
    ("month", "measure", "valid"),
    [
        ("2025-11", "净GMV", True),
        ("2024-11", "净GMV", False),
        ("2025-11", "实付GMV", False),
        ("11", "净GMV", False),
        ("2025-13", "净GMV", False),
    ],
)
def test_explicit_month_normalization_keeps_the_requested_year_and_measure(month, measure, valid):
    run = Run(
        id="sample",
        mode="local",
        model="fixture",
        question="示例",
        rows=[{"月份": month, measure: 1}],
    )
    observed = field.normalize(56, run)
    assert observed == ([[11, 1]] if valid else [[month, 1]])
    assert field.normalize(57, run) == [[month, 1]]


def test_one_fixed_reason_can_be_a_label_without_losing_other_group_keys():
    run = Run(
        id="sample",
        mode="local",
        model="fixture",
        question="示例",
        rows=[{"原因": "质量问题", "退款金额": 5}],
    )
    assert field.normalize(20, run) == [[5]]
    assert field.normalize(15, run) == [["质量问题", 5]]
    run.rows[0]["原因"] = "履约延迟"
    assert field.normalize(20, run) == [["履约延迟", 5]]


@pytest.mark.parametrize(
    "state",
    [
        {"mode": "remote"},
        {"memories": [1]},
        {"truncated": True},
        {"audit": None},
        {"audit": SimpleNamespace(decision="block")},
        {"status": "error"},
    ],
)
def test_only_complete_local_isolated_reports_are_accepted(state):
    run = SimpleNamespace(
        mode="local",
        memories=[],
        truncated=False,
        audit=SimpleNamespace(decision="allow"),
        status="completed",
    )
    vars(run).update(state)
    agent = SimpleNamespace(ask=lambda *args, **kwargs: run)
    with pytest.raises(ValueError):
        field._current(agent, 1, "经营问题", [[1]])


def test_money_percentages_and_calendar_are_independent_of_agent_planning():
    assert reference._cents(1.01) == 101
    assert reference._cents(None) == 0
    with pytest.raises(ValueError, match="分"):
        reference._cents(0.001)
    assert reference._change(4, 2) == 100
    assert reference._change(4, 2, points=True) == 2
    assert reference._change(0.04, 0, points=True) == 0.04
    with pytest.raises(ValueError, match="分母"):
        reference._change(2, 0)
    assert reference._period(2024, 2) == ("2024-02-01", "2024-02-29")
    assert reference._period(2025, 4, True) == ("2025-10-01", "2025-12-31")
    assert (
        reference._conversion(
            [{"conversions": 1, "visitors": 1}, {"conversions": 0, "visitors": 99}]
        )
        == 1
    )
    assert (
        reference._repeat_rate(
            [
                {"uid": 1, "net": 200},
                {"uid": 1, "net": 0},
                {"uid": 2, "net": 30},
                {"uid": 2, "net": 1},
                {"uid": 3, "net": 0},
            ]
        )
        == 50
    )


@pytest.fixture(scope="module")
def historical(tmp_path_factory):
    # Reuse one fresh set of facts without invoking the planner or model.
    path = ensure_warehouse(tmp_path_factory.mktemp("original") / "small # 仓库.sqlite3")
    expected = reference.reference_results(path)
    questions, records = field.frozen_inputs()
    cases = []
    for n, (q, record) in enumerate(zip(questions, records, strict=True), 1):
        verdict = field.judge(n, record["status"], record["actual"], expected[n])
        assert verdict == record["verdict"], n
        response = field.Result(
            verdict, record["metric"], record["actual"], record.get("message", "")
        )
        cases.append(field.Case(n, q, expected[n], response, response))
    return cases


def test_reference_results_preserve_periods_and_order_grains(historical):
    rows = {c.number: c.reference for c in historical}
    assert len(rows) == 60
    assert rows[12] == [[22431.89, 19074.93, -14.97]]
    assert len(rows[27]) == 31
    assert sum(v for _, v in rows[27]) == sum(v for _, v in rows[28]) == 232
    assert sum(v for _, v in rows[33]) == 204
    assert rows[36] == [[8]] and rows[37] == [[494]]
    assert rows[38] == [[275522.30]]
    assert rows[44] == [[128857.38]]
    assert rows[45] == [[65696.11]]
    assert rows[46] == [[1263040.90]]
    assert rows[47] == [[476.29]]


def test_reference_reader_must_not_create_an_empty_warehouse(tmp_path):
    path = tmp_path / "missing.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        reference.reference_results(path)
    assert not path.exists()


def test_report_checks_abbreviated_rows_even_if_the_subtotal_is_unchanged(historical):
    case = historical[26]
    altered = [list(row) for row in case.current.actual]
    altered[0][1] += 1
    altered[1][1] -= 1
    changed = replace(case, current=replace(case.current, actual=altered))
    revised = [changed if r.number == 27 else r for r in historical]
    assert field._actual(case, case.current) == field._actual(changed, changed.current)
    assert field._digest(historical) != field._digest(revised)
    assert field.render(historical) != field.render(revised)
    with pytest.raises(ValueError, match="60"):
        field.render(historical[:-1])


def test_evaluation_uses_original_text_without_gold_id_or_memory(monkeypatch, historical):
    first = historical[0]
    calls = []

    class TestAgent:
        def __init__(self, settings, client):
            assert client.mode == "local"
            self.warehouse = settings.warehouse

        def ask(self, question, *, memory):
            calls.append((question, memory))
            return SimpleNamespace(
                mode="local",
                memories=[],
                truncated=False,
                audit=SimpleNamespace(decision="allow"),
                status="completed",
                rows=[{"净GMV": first.reference[0][0]}],
                metric_id="net_gmv",
                message="",
            )

    monkeypatch.setattr(field, "Agent", TestAgent)
    monkeypatch.setattr(field, "reference_results", lambda _: {1: first.reference})
    assert field.evaluate(1) == [first]
    assert calls == [(first.question, False)]
    monkeypatch.setattr(field, "reference_results", lambda _: {1: [[1]]})
    with pytest.raises(ValueError, match="历史判定"):
        field.evaluate(1)
    assert len(calls) == 1


def test_check_never_writes_in_success_drift_or_missing_cases(
    monkeypatch, tmp_path, historical, capsys
):
    report = tmp_path / "report.md"
    monkeypatch.setattr(field, "REPORT", report)
    monkeypatch.setattr(field, "evaluate", lambda _: historical)
    assert field.main(["--check"]) == 1
    assert not report.exists()
    assert field.main([]) == 0
    data = report.read_bytes()
    assert data == field.render(historical).encode("utf-8")
    assert b"\r" not in data
    for expected_code in (0, 1):
        if expected_code:
            report.write_bytes(data + b"altered")
        os.utime(report, (1_600_000_000, 1_600_000_000))
        before = report.read_bytes(), report.stat().st_mtime_ns
        assert field.main(["--check"]) == expected_code
        assert before == (report.read_bytes(), report.stat().st_mtime_ns)
    assert "不符" in capsys.readouterr().err


def test_cli_single_case_prints_raw_rows_without_writing_report(
    monkeypatch, tmp_path, historical, capsys
):
    report = tmp_path / "report.md"
    monkeypatch.setattr(field, "REPORT", report)
    monkeypatch.setattr(field, "evaluate", lambda n: [historical[n - 1]])
    assert field.main(["--case", "28"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["number"] == 28
    assert result["before"]["actual"] == [[232]]
    assert len(result["reference"]) == 4
    assert not report.exists()


@pytest.mark.parametrize("args", [["--case", "0"], ["--case", "61"], ["--case", "1", "--check"]])
def test_case_mode_rejects_invalid_numbers_and_partial_checks(args):
    with pytest.raises(SystemExit) as error:
        field.main(args)
    assert error.value.code == 2
