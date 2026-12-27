"""Exercise repair on a real SQLite file with deterministic execution budgets."""

import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.agent.healing import ExecutionFailed, run_with_repair, validate_plan
from backend.guardrails import GuardViolation, execution, guard_sql

COUNT = "SELECT COUNT(*) AS n FROM orders"
EMPTY = "SELECT order_id FROM orders WHERE status='cancelled'"


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("repair") / "snapshot.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE users (user_id INTEGER PRIMARY KEY, region TEXT);
            CREATE TABLE orders (order_id INTEGER PRIMARY KEY, user_id INTEGER, status TEXT);
            INSERT INTO users VALUES (1, '华东');
        """)
        db.executemany("INSERT INTO orders VALUES (?, 1, 'paid')", ((n,) for n in range(600)))
    return path


@pytest.mark.parametrize(
    ("bad", "diagnostic"),
    [
        ("SELECT wrong_column FROM orders", "no such column: wrong_column"),
        ("SELECT user_id FROM users u JOIN orders o ON u.user_id=o.user_id", "ambiguous column"),
        ("SELECT 1 AS n, 2 AS n", "invalid SQL"),
        ("SELECT FROM orders", "syntax error"),
        ("SELECT order_id FROM orders WHERE status='completed'", "empty result"),
        ("SELECT SUM(order_id) FROM orders WHERE status='completed'", "empty result"),
    ],
)
def test_rewrite_uses_db_diagnostic_and_revalidates(warehouse, bad, diagnostic):
    rewrite = Mock(return_value=COUNT)
    result = run_with_repair(warehouse, bad, rewrite)
    rewrite.assert_called_once_with(bad, diagnostic, 1)
    assert result.sql == guard_sql(COUNT)
    assert result.rows == [{"n": 600}]
    assert [(r.attempt, r.succeeded) for r in result.repairs] == [(1, True)]


def test_timeout_is_real_sqlite_interrupt_not_wall_clock_race(warehouse, monkeypatch):
    # The full scan runs more VM instructions than the count-only equivalent.
    monkeypatch.setattr(execution, "_MAX_VM_STEPS", 100)
    monkeypatch.setattr(execution, "_CALLBACK_INTERVAL", 100)
    sql = "SELECT SUM(CASE WHEN order_id IS NOT NULL THEN 1 ELSE 0 END) AS n FROM orders"
    rewrite = Mock(return_value=COUNT)
    result = run_with_repair(warehouse, sql, rewrite)
    rewrite.assert_called_once_with(sql, "timeout", 1)
    assert result.rows == [{"n": 600}]
    assert result.repairs[0].succeeded


def test_syntax_and_sqlite_retries_share_one_three_attempt_budget(warehouse):
    history = []
    rewrite = Mock(
        side_effect=[
            "SELECT missing_1 FROM orders",
            "SELECT missing_2 FROM orders",
            "SELECT missing_3 FROM orders",
            COUNT,
        ]
    )
    statement = validate_plan("SELECT FROM orders", rewrite, history)
    with pytest.raises(ExecutionFailed) as failed:
        run_with_repair(warehouse, statement, rewrite, prior=history, max_retries=100)
    assert [call.args[2] for call in rewrite.call_args_list] == [1, 2, 3]
    assert [repair.attempt for repair in failed.value.repairs] == [1, 2, 3]
    assert not failed.value.repairs[-1].succeeded


def test_stop_before_fourth_invalid_syntax_rewrite():
    rewrite = Mock(side_effect=["SELECT 1 +", "SELECT 2 +", "SELECT 3 +", COUNT])
    with pytest.raises(ExecutionFailed) as failed:
        validate_plan("SELECT FROM orders", rewrite, [])
    assert rewrite.call_count == 3
    assert not any(item.succeeded for item in failed.value.repairs)


@pytest.mark.parametrize("budget", [-1, 0, 1, 2, 3, 99])
def test_rewrite_budget_is_clamped(warehouse, budget):
    rewrite = Mock(side_effect=lambda _sql, _error, n: f"SELECT missing_{n} FROM orders")
    with pytest.raises(ExecutionFailed) as failed:
        run_with_repair(warehouse, "SELECT missing_0 FROM orders", rewrite, max_retries=budget)
    assert len(failed.value.repairs) == rewrite.call_count == min(3, max(0, budget))


@pytest.mark.parametrize("phase", ["validate", "execute"])
@pytest.mark.parametrize("dangerous", ["SELECT email FROM users", "DELETE FROM orders"])
def test_safety_failure_never_triggers_a_rewrite(warehouse, phase, dangerous):
    rewrite = Mock(return_value=COUNT)
    with pytest.raises(GuardViolation):
        if phase == "validate":
            validate_plan(dangerous, rewrite, [])
        else:
            run_with_repair(warehouse, dangerous, rewrite)
    rewrite.assert_not_called()


@pytest.mark.parametrize("phase", ["validate", "execute"])
def test_repaired_sql_cannot_bypass_the_next_guard(warehouse, phase):
    rewrite = Mock(side_effect=["SELECT email FROM users", COUNT])
    with pytest.raises(GuardViolation) as blocked:
        if phase == "validate":
            validate_plan("SELECT FROM orders", rewrite, [])
        else:
            run_with_repair(warehouse, "SELECT missing FROM orders", rewrite)
    assert blocked.value.layer == "pii"
    assert rewrite.call_count == 1


@pytest.mark.parametrize("attempt", [None, EMPTY, guard_sql(EMPTY)])
def test_empty_results_keep_the_filter_and_stop_repeating(warehouse, attempt):
    rewrite = Mock(return_value=attempt)
    result = run_with_repair(warehouse, EMPTY, rewrite)
    rewrite.assert_called_once_with(EMPTY, "empty result", 1)
    assert result.sql == guard_sql(EMPTY)
    assert result.rows == result.repairs == []


def test_zero_result_is_business_data_and_does_not_trigger_repair(warehouse):
    rewrite = Mock()
    result = run_with_repair(warehouse, COUNT + " WHERE status='cancelled'", rewrite)
    assert result.rows == [{"n": 0}]
    rewrite.assert_not_called()


def test_cyclic_rewrite_fails_closed_without_disclosing_the_identifier(warehouse):
    bad = "SELECT not_in_schema FROM orders"
    rewrite = Mock(side_effect=["SELECT another_missing_field FROM orders", bad])
    with pytest.raises(ExecutionFailed) as exc:
        run_with_repair(warehouse, bad, rewrite)
    assert rewrite.call_count == 2 and len(exc.value.repairs) == 1
    assert "not_in_schema" not in str(exc.value)
    assert "another_missing_field" not in str(exc.value)


@pytest.mark.parametrize("answer", [None, "SELECT FROM orders"])
def test_invalid_syntax_never_retries_an_identical_or_missing_plan(answer):
    rewrite = Mock(return_value=answer)
    with pytest.raises(ExecutionFailed) as failed:
        validate_plan("SELECT FROM orders", rewrite, [])
    assert failed.value.repairs == []
    rewrite.assert_called_once_with("SELECT FROM orders", "syntax error", 1)
