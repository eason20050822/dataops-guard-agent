"""Small counterexamples with known answers. Equal amounts defeat SUM(DISTINCT)."""

import sqlite3
from contextlib import closing
from threading import Barrier, get_ident

import pytest

from backend.agent import healing
from backend.agent.grounding import ground
from backend.agent.healing import ExecutionFailed, run_with_repair
from backend.agent.planner import compile_sql
from backend.contracts import probes
from backend.contracts.compiler import compile_contract
from backend.contracts.models import ContractAudit
from backend.contracts.runtime import ContractRunner
from backend.contracts.verifier import verify_sql
from backend.guardrails import GuardViolation, execute_readonly
from backend.warehouse.schema import SCHEMA

ASK = "2025年3月华东含家居商品的整单实付 GMV"
JOIN = """
SELECT SUM(o.paid_amount) AS total FROM orders o
JOIN users u ON u.user_id=o.user_id
JOIN order_items i ON i.order_id=o.order_id JOIN products p ON p.product_id=i.product_id
WHERE o.status='paid' AND u.is_test=0 AND u.region='华东'
AND o.order_date >= '2025-03-01' AND o.order_date < '2025-04-01'
AND p.category='家居'
"""
SINGLE = """
SELECT SUM(o.paid_amount) AS total FROM orders o
JOIN users u ON u.user_id=o.user_id
WHERE o.status='paid' AND u.is_test=0 AND u.region='华东'
AND o.order_date >= '2025-03-01' AND o.order_date < '2025-04-01'
"""
ITEMS = "SELECT i.order_id FROM order_items i JOIN products p ON p.product_id=i.product_id WHERE p.category='家居'"


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("probe") / "小额订单.sqlite3"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(SCHEMA)
        conn.executescript("""
        INSERT INTO users VALUES
        (1,'2024-12-01','华东','自然',0,'a','a1'),
        (2,'2024-12-01','华东','广告',1,'b','b1'),
        (3,'2024-12-01','西部','广告',0,'c','c1');
        INSERT INTO campaigns VALUES (1,'season','自然','2025-01-01','2025-03-31',50);
        INSERT INTO orders VALUES
        (1,1,'2025-03-01','paid',100,1,2),
        (2,1,'2025-03-31','paid',100,1,3),
        (3,2,'2025-03-14','paid',200,1,1),
        (4,1,'2025-03-20','cancelled',0,1,0),
        (5,3,'2025-04-01','paid',50,1,4);
        INSERT INTO products VALUES
        (1,'X1','甲','家居',1),(2,'X2','乙','家居',1),(3,'X3','丙','运动',1);
        INSERT INTO order_items VALUES
        (1,1,1,1,25,'N25Q1'),(2,1,2,1,75,'N25Q1'),
        (3,2,1,1,100,'N25Q1'),(4,3,1,1,200,'N25Q1'),
        (5,4,3,1,75,'N25Q1'),(6,5,3,1,50,'N25Q2');
        """)
    return path


def runner(path, question=ASK, mode="full"):
    return ContractRunner(
        path, ContractAudit(contract=compile_contract(ground(question, [])), strategy=mode)
    )


def test_counterfactual_rejects_repeated_primary_key_even_with_valid_scope(db):
    assert execute_readonly(db, JOIN) == [{"total": 300.0}]
    ast = runner(db, mode="ast")
    assert ast.execute(JOIN, None).rows == [{"total": 300.0}]
    assert not ast.attempts[0].probes
    assert any(ch.state == "warn" and ch.key == "grain" for ch in ast.attempts[0].checks)
    full = runner(db)
    with pytest.raises(ExecutionFailed):
        full.execute(JOIN, None)
    (step,) = full.attempts
    (p,) = step.probes
    assert (step.status, p.kind, p.state, p.joined, p.distinct_keys, p.factor) == (
        "probe",
        "fanout",
        "multiplied",
        3,
        2,
        1.5,
    )
    assert "EXISTS" in step.diagnostic and "300" not in step.diagnostic
    wrong = JOIN.replace("SUM(o.", "SUM(DISTINCT o.")
    assert execute_readonly(db, wrong) == [{"total": 100.0}]
    assert not verify_sql(wrong, full.contract).passed


@pytest.mark.parametrize(
    "query",
    [
        SINGLE
        + " AND EXISTS (SELECT 1 FROM order_items i JOIN products p USING(product_id) WHERE i.order_id=o.order_id AND p.category='家居')",
        SINGLE + f" AND o.order_id IN ({ITEMS})",
        SINGLE.replace(
            "WHERE",
            f"JOIN ({ITEMS.replace('SELECT ', 'SELECT DISTINCT ')}) matched ON matched.order_id=o.order_id WHERE",
        ),
        f"WITH matched AS ({ITEMS} GROUP BY i.order_id) "
        + SINGLE.replace("WHERE", "JOIN matched USING(order_id) WHERE"),
    ],
)
def test_semi_join_and_preaggregated_key_set_do_not_inflate_equal_payments(db, query):
    r = runner(db)
    v = verify_sql(query, r.contract)
    assert v.passed, [(x.key, x.observed) for x in v.checks if x.state == "fail"]
    assert r.execute(query, None).rows == [{"total": 200.0}]
    assert r.attempts[0].probes[0].factor == 1


@pytest.mark.parametrize(
    "membership",
    [
        "EXISTS (SELECT 1 FROM order_items i JOIN products p USING(product_id) WHERE i.order_id=i.order_id AND p.category='家居')",
        "EXISTS (SELECT 1 FROM order_items i JOIN products p USING(product_id) WHERE i.order_id=o.user_id AND p.category='家居')",
        "EXISTS (SELECT 1 FROM order_items i JOIN products p USING(product_id) WHERE i.order_id=o.order_id OR p.category='家居')",
        "EXISTS (SELECT COUNT(*) FROM order_items i JOIN products p USING(product_id) WHERE i.order_id=o.order_id AND p.category='家居')",
        f"o.order_id IN ({ITEMS} LIMIT 1)",
        f"o.user_id IN ({ITEMS})",
        "o.order_id IN (SELECT i.item_id FROM order_items i JOIN products p USING(product_id) WHERE p.category='家居')",
    ],
)
def test_unproven_membership_never_reaches_the_counter(db, membership):
    r = runner(db)
    v = verify_sql(SINGLE + " AND " + membership, r.contract)
    assert not v.passed
    with pytest.raises(ValueError):
        probes.count_sql(v, r.contract)


def test_item_grain_and_distinct_order_count_are_not_amount_fanout(db):
    lines = runner(db, "2025年3月华东家居商品销量")
    assert lines.contract.grain == ("order_items.item_id",)
    assert lines.execute(JOIN.replace("SUM(o.paid_amount)", "SUM(i.quantity)"), None).rows == [
        {"total": 3}
    ]
    assert lines.attempts[0].probes[0].factor == 1.0
    distinct = runner(db, "2025年3月华东含家居商品的支付订单数")
    query = JOIN.replace("SUM(o.paid_amount)", "COUNT(DISTINCT o.order_id)")
    assert distinct.execute(query, None).rows == [{"total": 2}]
    assert distinct.attempts[0].probes[0].state == "invariant"


def test_real_zero_empty_and_uncovered_period_keep_the_original_scope(db):
    # COUNT(*) is one row containing zero. An absent SUM is SQL NULL.
    for metric in ["支付订单数", "实付 GMV"]:
        for month, coverage in [(3, "ok"), (8, "empty")]:
            q = f"2025年{month}月华南{metric}"
            data = ground(q, [])
            r = runner(db, q)
            result = r.execute(
                compile_sql(data.intent, data.context),
                lambda *_: pytest.fail("unexpected widening"),
            )
            if metric == "支付订单数" and coverage == "ok":
                assert result.rows == [{"支付订单数": 0}]
            else:
                assert not result.rows
            counter, baseline = r.attempts[0].probes
            assert counter.state == "empty" and counter.joined == 0
            assert baseline.state == coverage and baseline.kind == "baseline"
            assert not result.repairs


def test_invalid_enums_and_dates_have_safe_candidates_and_no_bad_dispatch(db, monkeypatch):
    bad = SINGLE.replace("'paid'", "'paidx'").replace("2025-03-01", "2025/03/01")
    r = runner(db, "2025年3月华东实付 GMV")
    seen = []

    def repair(previous, diagnostic, attempt):
        assert attempt == 1
        assert "paidx" not in diagnostic and "paid、cancelled" in diagnostic
        assert "2025-03-01" in diagnostic and "ISO" in diagnostic
        return SINGLE

    def read(*args, **kwargs):
        seen.append(args[1])
        return execute_readonly(*args, **kwargs)

    monkeypatch.setattr(healing, "execute_readonly", read)
    result = run_with_repair(db, bad, repair, semantic=r)
    assert len(seen) == 1 and "paidx" not in seen[0]
    assert result.rows == [{"total": 200.0}]
    assert [p.kind for p in r.attempts[0].probes] == ["enum", "date"]
    assert [step.status for step in r.attempts] == ["semantic", "accepted"]


def test_probe_runs_concurrently_on_a_separate_reader_and_cannot_publish_on_timeout(
    db, monkeypatch
):
    rendezvous = Barrier(2, timeout=6)
    readers = set()

    def hook(*args, **kwargs):
        readers.add(get_ident())
        rendezvous.wait()
        return execute_readonly(*args, **kwargs)

    monkeypatch.setattr(healing, "execute_readonly", hook)
    monkeypatch.setattr(probes, "execute_readonly", hook)
    r = runner(db, "2025年3月华东实付 GMV")
    assert r.execute(SINGLE, None).rows
    assert len(readers) == 2

    def timeout(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(probes, "execute_readonly", timeout)
    monkeypatch.setattr(healing, "execute_readonly", execute_readonly)
    r = runner(db, "2025年3月华东实付 GMV")
    with pytest.raises(ExecutionFailed):
        r.execute(SINGLE, None)
    assert r.attempts[0].probes[0].state == "inconclusive"


def test_security_denial_in_secondary_reader_terminates_without_a_rewrite(db, monkeypatch):
    def denied(*args, **kwargs):
        raise GuardViolation("sql", "database_denied", "denied")

    monkeypatch.setattr(probes, "execute_readonly", denied)
    r = runner(db, "2025年3月华东实付 GMV")
    with pytest.raises(GuardViolation):
        r.execute(SINGLE, lambda *_: pytest.fail("unsafe retry"))
