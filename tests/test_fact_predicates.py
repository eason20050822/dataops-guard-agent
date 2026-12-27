"""Fact predicates operate before grouping and cannot modify metric definitions."""

import operator
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.planner import compile_sql
from backend.agent.predicates import Bound, Clarify
from backend.config import Settings
from backend.llm import LLMClient
from backend.warehouse import build_warehouse


@pytest.fixture(scope="module", params=[42, 73])
def warehouse(request, tmp_path_factory):
    env = Settings(tmp_path_factory.mktemp("predicates"))
    build_warehouse(env.warehouse, request.param)
    with closing(sqlite3.connect(f"{env.warehouse.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        facts = db.execute("""
            SELECT o.order_date, o.paid_amount, r.amount, t.created_at, t.category,
                   t.satisfaction, t.resolution_hours, u.region
            FROM orders o JOIN users u USING(user_id)
            LEFT JOIN refunds r USING(order_id)
            LEFT JOIN support_tickets t USING(order_id)
            WHERE u.is_test=0 AND o.status='paid' AND o.order_date LIKE '2025-%'
        """).fetchall()
    return Agent(env, LLMClient(mode="local")), facts


@pytest.mark.parametrize(
    ("question", "key", "field", "relation", "value"),
    [
        ("订单实付低于 500 元的订单数", "支付订单数", "paid_amount", operator.lt, "500"),
        ("2025年实付超过500元的支付订单数", "支付订单数", "paid_amount", operator.gt, "500"),
        (
            "2025年实付金额不低于499.90元的支付订单数",
            "支付订单数",
            "paid_amount",
            operator.ge,
            "499.90",
        ),
        ("2025年实付金额≤499.90元的订单数", "支付订单数", "paid_amount", operator.le, "499.90"),
        ("2025年单笔实付等于499.90元的订单数", "支付订单数", "paid_amount", operator.eq, "499.90"),
        ("2025年退款金额超过300元的退款订单数", "退款单数", "amount", operator.gt, "300"),
        ("2025年退款额不超过500.11元的订单数", "退款单数", "amount", operator.le, "500.11"),
        ("2025年工单满意度低于3分的工单数", "工单数", "satisfaction", operator.lt, "3"),
        ("2025年工单解决时长至少24小时的工单数", "工单数", "resolution_hours", operator.ge, "24"),
    ],
)
def test_bound_is_applied_per_record_in_the_proper_unit(
    warehouse, question, key, field, relation, value
):
    agent, facts = warehouse
    expected = sum(
        r[field] is not None and relation(Decimal(str(r[field])), Decimal(value)) for r in facts
    )
    answer = agent.ask(question, memory=False)
    assert answer.status == "completed", answer.message
    assert answer.rows == [{key: expected}] and "CAST(ROUND(" in answer.sql
    assert "逐行筛选" in ground(question, []).prompt
    assert "再计数" in answer.analysis.caveat


def test_ticket_time_filter_and_threshold_compose(warehouse):
    agent, facts = warehouse
    answer = agent.ask("2025年11月按工单创建日统计工单解决时长超过24小时的单量", memory=False)
    total = sum(
        bool(r["created_at"])
        and r["created_at"].startswith("2025-11")
        and r["resolution_hours"] > 24
        for r in facts
    )
    assert answer.rows == [{"工单数": total}]
    assert "t.created_at" in answer.sql and "t.resolution_hours" in answer.sql
    assert "24 小时" in answer.period and "按工单创建日" in answer.period


def test_weekends_and_their_complement_partition_the_same_year(warehouse):
    agent, facts = warehouse
    weekends = agent.ask("2025年周末支付订单数", memory=False)
    others = agent.ask("2025年支付订单数排除周六和周日", memory=False)
    expected = sum(date.fromisoformat(r["order_date"]).weekday() >= 5 for r in facts)
    assert weekends.rows == [{"支付订单数": expected}]
    assert others.rows == [{"支付订单数": len(facts) - expected}]
    assert "周六日" in weekends.period and "周一至周五" in others.period
    assert "按自然星期" in ground(weekends.question, []).prompt
    assert "调休" in weekends.analysis.caveat
    daily = agent.ask("2025年12月华南每日支付订单数，排除周六周日", memory=False)
    assert daily.status == "completed" and daily.rows
    assert all(date.fromisoformat(r["日期"]).weekday() < 5 for r in daily.rows)


@pytest.mark.parametrize(
    "query",
    [
        "实付超过-3元的订单数",
        "实付金额低于500.005元的订单数",
        "实付金额低于1e3元的订单数",
        "退款金额大于500小时的退款单数",
        "满意度超过6分的工单数",
        "解决时长低于1分的工单数",
        "实付超过500元且退款金额超过50元的订单数",
        "实付不少于300元且低于600元的订单数",
        "实付少于100的订单数",
        "订单实付超过300元以上的订单数",
        "排除实付金额大于50元的订单数",
        "近3个周末的订单数",
        "周末和周一的订单量",
        "只看工作日订单数",
        "2025年节假日和周末的订单数",
        "周末高价值客户数",
        "周末按区域分析净GMV为什么下降",
        "满意度低于3分的平均解决时长",
    ],
)
def test_ambiguous_unsupported_and_invalid_conditions_clarify(query):
    with pytest.raises(Clarify):
        item = ground(query, [])
        compile_sql(item.intent, item.context)


@pytest.mark.parametrize(
    "param",
    [
        Bound("库存", ">", 120),
        Bound("实付金额", "约", 100),
        Bound("实付金额", ">", True),
        Bound("实付金额", ">", -1),
        Bound("实付金额", ">", 10**10),
        Bound("实付金额", ">", 1.0),
        Bound("满意度", "<", 250),
        object(),
    ],
)
def test_compiler_validates_the_complete_bound_again(param):
    data = ground("支付订单数", [])
    with pytest.raises(Clarify):
        compile_sql(replace(data.intent, bound=param), data.context)
