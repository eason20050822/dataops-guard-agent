"""Check published snapshots and business invariants through real SQLite queries."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from backend import warehouse


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return warehouse.ensure_warehouse(tmp_path_factory.mktemp("数仓 #") / "default.sqlite")


@pytest.fixture(scope="module")
def facts(snapshot):
    with closing(sqlite3.connect(f"{snapshot.as_uri()}?mode=ro", uri=True)) as db:
        yield db


def test_all_eight_tables_and_relations(snapshot, facts):
    rows = warehouse.stats(snapshot)
    tables = {r[0] for r in facts.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == rows.keys() == set(warehouse.TABLES)
    assert len(tables) == 8
    assert rows["order_items"] > rows["orders"] > 20_000
    assert rows["daily_traffic"] == 731 * 4 * 4
    assert facts.execute("PRAGMA foreign_key_check").fetchall() == []
    assert facts.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert facts.execute("SELECT MIN(order_date),MAX(order_date) FROM orders").fetchone() == (
        "2024-01-01",
        "2025-12-31",
    )


def test_sales_and_refunds_reconcile_in_cents(facts):
    assert not facts.execute("""
        SELECT o.order_id
        FROM orders o
        LEFT JOIN order_items i USING(order_id)
        GROUP BY o.order_id
        HAVING COUNT(i.item_id)=0 OR
               (o.status='paid' AND ROUND(o.paid_amount*100)<>SUM(ROUND(i.unit_price*100)*i.quantity))
               OR (o.status='cancelled' AND o.paid_amount<>0)
    """).fetchone()
    assert not facts.execute("""
        SELECT o.order_id
        FROM orders o JOIN users u USING(user_id) JOIN campaigns c USING(campaign_id)
        LEFT JOIN refunds r USING(order_id) LEFT JOIN support_tickets s USING(order_id)
        WHERE o.order_date NOT BETWEEN c.start_date AND c.end_date OR u.channel<>c.channel
           OR o.order_date<u.signup_date OR r.refund_date NOT BETWEEN o.order_date AND '2025-12-31'
           OR s.created_at NOT BETWEEN o.order_date AND '2025-12-31'
           OR r.amount>o.paid_amount OR (r.reason='履约延迟' AND o.delivery_days<=7)
    """).fetchone()
    full, partial = facts.execute("""
        SELECT SUM(r.amount=o.paid_amount), SUM(r.amount<o.paid_amount)
        FROM orders o JOIN refunds r USING(order_id)
    """).fetchone()
    assert full > partial > 100


def test_traffic_reconciles_after_aggregation(facts):
    assert not facts.execute("""
        WITH paid AS (
            SELECT order_date AS traffic_date, region, channel, COUNT(*) AS orders
            FROM orders JOIN users USING(user_id)
            WHERE is_test=0 AND status='paid'
            GROUP BY 1,2,3
        )
        SELECT 1 FROM daily_traffic t LEFT JOIN paid p USING(traffic_date,region,channel)
        WHERE t.conversions<>COALESCE(p.orders,0)
    """).fetchone()


def test_seasonality_and_repeat_cohorts(facts):
    monthly = dict(
        facts.execute("""
        SELECT substr(order_date,6,2), COUNT(*)
        FROM orders
        WHERE order_date>='2025-01-01' AND status='paid' GROUP BY 1
    """)
    )
    assert monthly["11"] > monthly["02"] * 1.3
    # Compare months after registration for cohorts with six complete observation months.
    active = dict(
        facts.execute("""
        WITH purchases AS (
          SELECT DISTINCT u.user_id,
            12*(CAST(substr(order_date,1,4) AS int)-CAST(substr(signup_date,1,4) AS int))
              + CAST(substr(order_date,6,2) AS int)-CAST(substr(signup_date,6,2) AS int) AS m
          FROM orders JOIN users u USING(user_id)
          WHERE signup_date>='2024-02-01' AND signup_date<'2025-06-01'
            AND is_test=0 AND status='paid'
        )
        SELECT m, COUNT(*) FROM purchases GROUP BY m
    """)
    )
    assert active[0] > active[1] > active[2] > active[6] > 100


def test_east_q4_diagnosis_is_present_in_the_data(facts):
    # Join only the incident line to avoid multiplying order-level revenues.
    q3, q4 = facts.execute("""
        WITH incident AS (
            SELECT order_id FROM order_items JOIN products USING(product_id)
            WHERE sku='AX-17' AND batch_no='E25Q4'
        )
        SELECT SUM(paid_amount), SUM(paid_amount-COALESCE(r.amount,0)),
               AVG(r.refund_id IS NOT NULL), AVG(delivery_days>7),
               SUM(CASE WHEN i.order_id IS NOT NULL AND r.reason='履约延迟'
                   THEN r.amount ELSE 0 END)/SUM(r.amount)
        FROM orders o JOIN users USING(user_id)
        LEFT JOIN refunds r USING(order_id) LEFT JOIN incident i USING(order_id)
        WHERE is_test=0 AND status='paid' AND region='华东' AND order_date>='2025-07-01'
        GROUP BY order_date>='2025-10-01' ORDER BY order_date>='2025-10-01'
    """).fetchall()
    assert q4[0] > q3[0]  # Demand is up.
    assert 0.70 < q4[1] / q3[1] < 0.85  # Net receipts are down.
    assert q4[2] > 4 * q3[2] and q4[3] > 5 * q3[3]
    assert q4[4] > 0.80  # Most Q4 refund value traces back to that batch.


def test_concurrent_init_and_reproducibility(snapshot, tmp_path):
    path = tmp_path / "nested" / "warehouse.sqlite"
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(warehouse.ensure_warehouse, [path] * 6)) == [path] * 6
    assert path.read_bytes() == snapshot.read_bytes()
    assert list(path.parent.iterdir()) == [path]

    warehouse.build_warehouse(path, seed=100)
    changed = warehouse.stats(path)
    assert changed != warehouse.stats(snapshot)
    assert warehouse.stats(warehouse.ensure_warehouse(path)) == changed


def test_failed_rebuild_preserves_previous_snapshot(snapshot, tmp_path, monkeypatch):
    path = tmp_path / "previous.sqlite"
    path.write_bytes(snapshot.read_bytes())

    def fail_population(_db, _seed):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(warehouse, "populate", fail_population)
    with pytest.raises(RuntimeError, match="simulated failure"):
        warehouse.build_warehouse(path)
    assert path.read_bytes() == snapshot.read_bytes()
    assert list(tmp_path.iterdir()) == [path]


def test_unknown_files_are_never_overwritten(tmp_path):
    path = tmp_path / "other.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        warehouse.stats(path)
    assert not path.exists()
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE unrelated (id INT)")
    original = path.read_bytes()
    for initialize in (warehouse.ensure_warehouse, warehouse.build_warehouse):
        with pytest.raises(ValueError):
            initialize(path)
        assert path.read_bytes() == original
    path.write_bytes(b"not a database")
    with pytest.raises(ValueError):
        warehouse.ensure_warehouse(path)
    assert path.read_bytes() == b"not a database"
