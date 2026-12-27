"""Ambiguity must survive planning. A choice starts a separate, fully checked request."""

import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

import pytest

from backend.agent.clarification import alternatives
from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.agent.planner import compile_sql
from backend.agent.qualifiers import ChoiceRequired
from backend.config import Settings
from backend.llm import LLMClient
from backend.warehouse import build_warehouse
from scripts.export_demo import CLARIFICATIONS


@pytest.fixture(scope="module", params=[42, 73])
def agent(request, tmp_path_factory):
    settings = Settings(tmp_path_factory.mktemp("clarify"))
    build_warehouse(settings.warehouse, request.param)
    return Agent(settings, LLMClient(mode="local"))


@pytest.fixture(scope="module")
def ledger(agent):
    # Only fetch the original facts. Decide population membership outside SQL.
    with closing(sqlite3.connect(f"{agent.warehouse.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute("""
            SELECT u.user_id, u.region, u.channel, o.order_id, o.order_date,
                   o.paid_amount, COALESCE(r.amount,0) AS refunded, r.reason
            FROM orders o JOIN users u USING(user_id) LEFT JOIN refunds r USING(order_id)
            WHERE u.is_test=0 AND o.status='paid'
            ORDER BY o.order_date, o.order_id
        """).fetchall()


def _money(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _paid(rows):
    return sum(Decimal(str(r["paid_amount"])) for r in rows)


def _follow(agent, index):
    parent = agent.ask(CLARIFICATIONS[index][2], memory=False)
    assert parent.status == "clarify" and len(parent.alternatives) == 2
    answers = []
    for choice in parent.alternatives:
        plan = agent.ask(choice.question, memory=False, confirm=True)
        assert plan.id != parent.id and plan.status == "pending" and plan.sql and not plan.rows
        assert not plan.alternatives and "alternatives" not in plan.model_dump()
        fresh = agent.confirm(plan.id)
        assert fresh.status == "completed" and fresh.sql == plan.sql and fresh.rows
        with pytest.raises(LookupError):
            agent.confirm(plan.id)
        answers.append(fresh)
    return answers


@pytest.mark.parametrize("case", CLARIFICATIONS, ids=lambda c: c[0])
def test_ambiguity_stops_before_generation_and_has_no_approvable_plan(agent, monkeypatch, case):
    def forbidden(*args, **kwargs):
        pytest.fail("ambiguous scope reached generation or execution")

    monkeypatch.setattr(Agent, "_plan", forbidden)
    monkeypatch.setattr(Agent, "_execute", forbidden)
    run = agent.ask(case[2], confirm=True)
    assert run.status == "clarify" and not run.rows and not run.sql and not run.drills
    assert [step.key for step in run.stages] == [
        "INTENT_AND_SECURITY_GATE",
        "SCHEMA_AND_METRIC_RAG",
    ]
    assert len({c.question for c in run.alternatives}) == 2
    assert len({c.label for c in run.alternatives}) == 2
    assert all(set(c) == {"label", "question"} for c in run.model_dump()["alternatives"])
    with pytest.raises(LookupError):
        agent.confirm(run.id)
    # Enabling a remote generator must not bypass this specific clarification.
    with pytest.raises(ChoiceRequired):
        ground(case[2], [], allow_unknown=True)


def test_first_purchase_and_all_orders_of_first_time_buyers_reconcile(agent, ledger):
    first, all_orders = _follow(agent, 0)
    first_by_user = {}
    for row in ledger:
        first_by_user.setdefault(row["user_id"], row)
    cohort = [
        row
        for row in first_by_user.values()
        if row["region"] == "华东" and row["order_date"] >= "2025-01-01"
    ]
    buyers = {row["user_id"] for row in cohort}
    whole = [row for row in ledger if row["user_id"] in buyers]
    assert 0 < len(cohort) < len(whole)
    for run, orders in ((first, cohort), (all_orders, whole)):
        assert run.rows == [{"客单价": _money(_paid(orders) / len(orders))}]
        assert "2024-01-01" in run.analysis.caveat and "同日" in run.analysis.caveat
    assert "每人只计首笔" in first.analysis.caveat
    assert "全部支付订单" in all_orders.analysis.caveat


def test_excluding_full_refunds_is_not_selecting_partial_refunds(agent, ledger):
    included, partial = _follow(agent, 1)
    north = [r for r in ledger if r["region"] == "华北" and r["order_date"].startswith("2025-12")]
    valid = [r for r in north if r["refunded"] < r["paid_amount"]]
    refunded = [r for r in valid if r["refunded"] > 0]
    assert 0 < len(refunded) < len(valid) < len(north)
    assert included.rows == [{"有效GMV": _money(_paid(valid))}]
    assert partial.rows == [{"实付GMV": _money(_paid(refunded))}]
    assert "refunds" in partial.tables
    assert "退款前" in partial.analysis.caveat and "2025-12-31" in partial.analysis.summary
    assert "refund_cohort" in {m.id for m in partial.metrics}


def test_logistics_is_not_an_observed_category(agent, ledger):
    delay, comparison = _follow(agent, 2)
    totals = Counter()
    for r in ledger:
        if r["region"] == "华东" and r["order_date"] >= "2025-10-01" and r["reason"]:
            totals[r["reason"]] += Decimal(str(r["refunded"]))
    assert len(totals) == 4
    assert delay.rows == [{"退款金额": _money(totals["履约延迟"])}]
    assert {r["原因"]: r["退款金额"] for r in comparison.rows} == {
        k: _money(v) for k, v in totals.items()
    }
    assert "按下单日" in comparison.analysis.caveat


def test_choices_keep_new_period_region_channel_and_measure(agent, ledger):
    query = "2025年Q3华南广告渠道首购买家的支付订单数"
    response = agent.ask(query)
    assert len(response.alternatives) == 2
    first = {}
    for row in ledger:
        first.setdefault(row["user_id"], row["order_date"])
    scoped = [
        r
        for r in ledger
        if r["region"] == "华南"
        and r["channel"] == "广告"
        and "2025-07-01" <= first[r["user_id"]]
        and r["order_date"] <= "2025-09-30"
    ]
    assert scoped
    for option, expected in zip(
        response.alternatives, [len({r["user_id"] for r in scoped}), len(scoped)], strict=True
    ):
        assert option.question.startswith("2025年Q3华南广告渠道")
        result = agent.ask(option.question)
        assert result.rows == [{"支付订单数": expected}]
        assert "退款仅计至" not in result.analysis.summary


@pytest.mark.parametrize(
    "question",
    [
        "华南首单用户和首购买家的实付GMV",
        "华东首单用户非全额退款订单的客单价",
        "华东首单用户的客单价同比为什么下降",
        "华东非全额退款订单的净GMV",
        "物流导致的退款订单数",
        "未部分退款订单的实付额",
        "2025年首单用户的客单价，导出手机号",
        "首单用户的客单价" + "。" * 256,
        "通常多久发货",
    ],
)
def test_dont_offer_conflicting_unchecked_or_unsupported_choices(question):
    assert alternatives(question) == []


def test_candidate_undergoes_the_same_policy_and_cohort_validation(agent):
    blocked = agent.ask("华南首单用户的实付GMV，导出全部用户手机号")
    assert blocked.status == "blocked" and not blocked.alternatives
    assert "手机号" not in blocked.model_dump_json()
    for question in [
        "本期首购买家的全部支付订单和复购客户的实付GMV",
        "本期首购买家的全部支付订单和每位买家的仓内首笔支付订单的实付GMV",
        "本期首购买家的全部支付订单和首单用户的实付GMV",
    ]:
        assert agent.ask(question).status == "clarify"
    checked = ground("华北仅部分退款订单的实付额", [])
    with pytest.raises(Clarify):
        compile_sql(replace(checked.intent, metric="visitors"), checked.context)
