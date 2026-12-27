"""Exercise order membership, customer cohorts and the timestamp of the measured event."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.agent.planner import compile_sql
from backend.config import Settings
from backend.llm import LLMClient
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module", params=[42, 73])
def seeded(request, tmp_path_factory):
    settings = Settings(tmp_path_factory.mktemp("scope-specifics"))
    build_warehouse(settings.warehouse, request.param)
    return Agent(settings, LLMClient(mode="local"))


def control(agent, sql):
    with closing(sqlite3.connect(f"{agent.warehouse.as_uri()}?mode=ro", uri=True)) as db:
        return db.execute(sql).fetchall()


def test_membership_and_whole_order_values_reconcile_without_item_fan_out(seeded):
    head = "2025 Q4 华东"
    any_sku = seeded.ask(head + "含 AX-17 的支付订单数", memory=False)
    exclusive = seeded.ask(head + "只包含 AX-17 的支付订单数", memory=False)
    amount = seeded.ask(head + "含 AX-17 的整单实付金额", memory=False)
    item = seeded.ask(head + " AX-17 商品销售额", memory=False)
    template = """
        SELECT o.order_id, o.paid_amount,
               SUM(CASE WHEN p.sku='AX-17' THEN i.unit_price*i.quantity ELSE 0 END),
               MIN(p.sku='AX-17')
        FROM orders o JOIN users u USING(user_id)
        JOIN order_items i USING(order_id) JOIN products p USING(product_id)
        WHERE u.region='华东' AND u.is_test=0 AND o.status='paid'
          AND o.order_date BETWEEN '2025-10-01' AND '2025-12-31'
        GROUP BY o.order_id HAVING MAX(p.sku='AX-17')
    """
    ledger = control(seeded, template)
    assert any_sku.rows == [{"支付订单数": len(ledger)}]
    assert exclusive.rows == [{"支付订单数": sum(r[3] for r in ledger)}]
    assert amount.rows == [{"实付GMV": round(sum(r[1] for r in ledger), 2)}]
    assert item.rows == [{"商品销售额": round(sum(r[2] for r in ledger), 2)}]
    assert "NOT EXISTS" in exclusive.sql and "仅含" in exclusive.period
    assert "整单" in amount.analysis.caveat and "EXISTS" in amount.sql
    assert "NOT EXISTS" in ground(exclusive.question, []).prompt


def test_category_is_one_semijoin_even_with_multiple_matching_products(seeded):
    case = seeded.ask("2025年12月含数码商品的去重支付客户数", memory=False)
    total = control(
        seeded,
        """
        SELECT COUNT(DISTINCT o.user_id)
        FROM orders o JOIN users u USING(user_id)
        JOIN order_items i USING(order_id) JOIN products p USING(product_id)
        WHERE o.status='paid' AND u.is_test=0 AND p.category='数码'
          AND o.order_date BETWEEN '2025-12-01' AND '2025-12-31'
    """,
    )[0][0]
    assert case.rows == [{"付费用户数": total}] and "按买家去重" in case.analysis.caveat
    assert {"order_items", "products"} <= set(case.tables)
    assert seeded.ask("华东美妆类商品退款率", memory=False).status == "clarify"
    assert seeded.ask("华东含美妆商品的订单退款率", memory=False).status == "completed"


@pytest.mark.parametrize("text", ["新建的客服工单数", "创建的工单数", "工单数，按工单提交日统计"])
def test_ticket_creation_is_preserved_without_picking_order_date(seeded, text):
    result = seeded.ask("2025年12月每天" + text, memory=False)
    by_day = control(
        seeded,
        """
        SELECT created_at, COUNT(*) FROM support_tickets t
        JOIN orders o USING(order_id) JOIN users u USING(user_id)
        WHERE t.created_at LIKE '2025-12-%' AND u.is_test=0 AND o.status='paid'
        GROUP BY created_at ORDER BY created_at
    """,
    )
    assert result.rows == [{"日期": day, "工单数": value} for day, value in by_day]
    assert "按工单创建日" in result.period and "有匹配记录" in result.analysis.caveat


def test_cohorts_filter_the_measure_and_rebind_on_a_new_period(seeded):
    signup = seeded.ask("2025年12月华东新注册用户的实付GMV", memory=False)
    repeat = seeded.ask("2025年华东复购用户贡献的净GMV", memory=False)
    answers = control(
        seeded,
        """
      WITH ledger AS (
        SELECT o.user_id, o.order_date, o.paid_amount, u.signup_date,
               o.paid_amount - coalesce(r.amount,0) AS net
        FROM orders o JOIN users u USING(user_id) LEFT JOIN refunds r USING(order_id)
        WHERE u.is_test=0 AND o.status='paid' AND u.region='华东'
          AND o.order_date LIKE '2025-%'
      ), buyers AS (
        SELECT user_id, SUM(net>0) n FROM ledger GROUP BY user_id
      )
      SELECT ROUND(SUM(CASE WHEN signup_date LIKE '2025-12-%' AND order_date LIKE '2025-12-%'
                        THEN paid_amount ELSE 0 END),2),
             ROUND(SUM(CASE WHEN n>=2 THEN net ELSE 0 END),2)
      FROM ledger JOIN buyers USING(user_id)
    """,
    )[0]
    assert signup.rows == [{"实付GMV": answers[0]}]
    assert repeat.rows == [{"净GMV": answers[1]}]
    assert "本期复购买家" in repeat.period and "本期注册客户" in signup.period
    assert "repeat_rate" in {m.id for m in repeat.metrics}
    assert "new_users" in {m.id for m in signup.metrics}


def test_seven_day_anchor_includes_its_end_and_immediately_preceding_days(seeded):
    result = seeded.ask("截至2025年11月20日近7天，华北净GMV和上个7天相比增长多少？", memory=False)
    assert [r["周期"] for r in result.rows] == [
        "2025-11-07 至 2025-11-13",
        "2025-11-14 至 2025-11-20",
    ]
    assert len(result.drills[-1].rows) == 14
    assert seeded.ask("最近7天华东净GMV和上个30天相比", memory=False).status == "clarify"


@pytest.mark.parametrize(
    "text",
    [
        "2025年首单用户的平均客单价",
        "2025年华东复购用户的工单率和实付GMV",
        "2025年新注册用户的实付GMV同比",
        "2025 Q4 华东物流导致的退款金额",
        "2025年12月按订单日统计新建的客服工单数",
        "2025年复购客户的AX17实付金额",
    ],
)
def test_incomplete_cohort_information_does_not_expand_the_scope(seeded, text):
    result = seeded.ask(text, memory=False)
    assert result.status == "clarify" and not result.sql


@pytest.mark.parametrize("bad", [{"cohort": "曾经复购"}, {"exclusive": 1}, {"exclusive": True}])
def test_invalid_scopes_cannot_be_passed_to_the_compiler(bad):
    datum = ground("2025年支付订单数", [])
    with pytest.raises(Clarify):
        compile_sql(replace(datum.intent, **bad), datum.context)
