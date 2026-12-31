"""Contract properties over the whole metric catalogue, not benchmark IDs."""

from dataclasses import replace

import pytest

from backend.agent.grounding import Grounding, _rules, ground
from backend.agent.intent import SUPPORTED_METRICS, Clarify, Intent
from backend.agent.planner import Context, compile_sql, required_tables
from backend.contracts.compiler import compile_contract, eligible
from backend.contracts.measures import MEASURES
from backend.contracts.verifier import verify_sql
from backend.guardrails import GuardViolation, guard_sql
from backend.models import ConversationTrace

QUESTION = "2024 年 2 月西部按渠道看实付 GMV"
GOOD = """
    SELECT u.channel AS channel_name, SUM(o.paid_amount) AS amount
    FROM orders o JOIN users u ON u.user_id=o.user_id
    WHERE o.order_date BETWEEN '2024-02-01' AND '2024-02-29'
    AND u.is_test=0 AND o.status='paid' AND u.region='西部'
    GROUP BY u.channel
"""


def _binding(i: Intent):
    evidence = _rules(i, [])
    context = Context(tuple(required_tables(i)), frozenset(hit.id for hit in evidence))
    return Grounding(i, evidence, context, "", 0, 0)


@pytest.fixture(scope="module")
def contract():
    return compile_contract(ground(QUESTION, []))


def _issues(verdict):
    return {check.key for check in verdict.checks if check.state == "fail"}


@pytest.mark.parametrize("metric", sorted(SUPPORTED_METRICS))
def test_every_catalogue_measure_accepts_its_own_source_and_rejects_a_constant(metric):
    assert set(MEASURES) == SUPPORTED_METRICS
    i = Intent(metric=metric, dimension="渠道")
    data = _binding(i)
    c = compile_contract(data)
    assert c.metric == metric and c.grain and c.metric in c.evidence
    assert set(c.forbidden_columns) == {"phone", "email"}
    query = compile_sql(i, data.context)
    verdict = verify_sql(query, c)
    assert verdict.passed, _issues(verdict)
    # A matching label and a syntactically valid GROUP do not identify the metric.
    from sqlglot import exp, parse_one

    tree = parse_one(query, read="sqlite")
    tree.expressions[-1].replace(exp.Literal.number(0).as_("result"))
    assert "measure" in _issues(verify_sql(tree.sql(dialect="sqlite"), c))


@pytest.mark.parametrize(
    "question",
    [
        "2025年3月西部单笔实付金额大于500元的支付订单数",
        "2024年1月和3月按月统计访客人次",
        "2025 年按季度看净 GMV",
        "2024 Q4 只看周末华东按区域看实付 GMV",
        "2025 年 9 月按退款日统计部分退款金额",
        "2025 Q2 按工单创建日统计平均解决时长",
        "2024 年华东按商品看商品毛利前 3",
        "2025 Q2 含数码商品的整单实付 GMV",
        "2025年第3季度含 AX-22 的支付订单数",
        "2025 年退款原因为质量问题的退款单量",
        "2024 年本期注册客户的支付订单数",
        "2025 年仅部分退款订单的净 GMV",
    ],
)
def test_typed_windows_and_fact_filters_also_roundtrip(question):
    data = ground(question, [])
    assert eligible(data.intent)
    c = compile_contract(data)
    v = verify_sql(compile_sql(data.intent, data.context), c)
    assert v.passed, _issues(v)


def test_bound_slots_and_metric_evidence_are_required(contract):
    data = ground(QUESTION, [])
    trace = ConversationTrace(
        session_id="typed", resolved_question=QUESTION, inherited_slots=["region", "period"]
    )
    assert compile_contract(data, trace).inherited == ("region", "period")
    assert contract.grain == ("orders.order_id",)
    assert "order_items" in contract.forbidden_tables
    assert {"users", "orders"} == set(contract.required_tables)
    assert {"region", "paid", "official", "period", "dimension", "measure"} == {
        r.key for r in contract.requirements
    }
    for bad in [
        replace(data, evidence=[]),
        replace(data, intent=None),
        replace(data, context=replace(data.context, tables=("users",))),
        replace(data, context=replace(data.context, rules=frozenset())),
    ]:
        with pytest.raises(Clarify):
            compile_contract(bad)
    with pytest.raises(Clarify):
        compile_contract(replace(data, intent=replace(data.intent, region="未声明的区域")))
    with pytest.raises(Clarify):
        compile_contract(data, trace.model_copy(update={"compare_tests": True}))


@pytest.mark.parametrize(
    ("part", "replacement"),
    [
        ("GROUP BY u.channel", "GROUP BY 1"),
        ("GROUP BY u.channel", "GROUP BY channel_name"),
        ("u.user_id=o.user_id", "o.user_id=u.user_id AND u.is_test=0"),
        ("ON u.user_id=o.user_id", "USING(user_id)"),
        ("SUM(o.paid_amount)", "ROUND(SUM(o.paid_amount),2)"),
        ("u.is_test=0", "0=u.is_test"),
        ("u.is_test=0", "NOT u.is_test"),
        ("u.is_test=0", "u.is_test=FALSE"),
        ("u.region='西部'", "u.region IN ('西部')"),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "'2024-03-01'>o.order_date AND '2024-01-31'<o.order_date",
        ),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "DATE(o.order_date) >= '2024-02-01' AND o.order_date < '2024-03-01'",
        ),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "STRFTIME('%Y-%m', o.order_date) = '2024-02'",
        ),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "SUBSTR(o.order_date,1,7)='2024-02'",
        ),
        ("o.order_date BETWEEN '2024-02-01' AND '2024-02-29'", "o.order_date LIKE '2024-02-%'"),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "STRFTIME('%Y', o.order_date)='2024' AND STRFTIME('%m', o.order_date)='02'",
        ),
    ],
)
def test_equivalent_structures_are_not_semantic_drift(contract, part, replacement):
    previous = verify_sql(GOOD, contract)
    assert previous.passed
    new = verify_sql(GOOD.replace(part, replacement), contract, previous)
    assert new.passed and not any(d.lost for d in new.changes)


@pytest.mark.parametrize(
    ("part", "replacement", "failure"),
    [
        ("u.is_test=0", "u.is_test=1", "official"),
        ("u.is_test=0", "(u.is_test=0 OR u.region='西部')", "official"),
        ("u.is_test=0", "NOT (u.is_test=0)", "official"),
        ("u.is_test=0", "CASE WHEN u.is_test=0 THEN 1 ELSE 1 END=1", "official"),
        ("u.is_test=0", "o.is_test=0", "columns"),
        ("u.is_test=0", "EXISTS (SELECT 1 FROM users x WHERE x.is_test=0)", "official"),
        ("o.order_date", "u.signup_date", "period"),
        ("2024-02-29", "2024-02-28", "period"),
        ("2024-02-29", "2024-02-30", "period"),
        ("2024-02-01", "2024/2/01", "period"),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "STRFTIME('%Y', o.order_date)='2024' AND STRFTIME('%m', o.order_date) IN ('02','04')",
            "period",
        ),
        (
            "o.order_date BETWEEN '2024-02-01' AND '2024-02-29'",
            "STRFTIME('%m', o.order_date)='02'",
            "period",
        ),
        ("u.region='西部'", "u.region LIKE '西%'", "region"),
        ("o.status='paid'", "o.status IN ('paid','cancelled')", "paid"),
        ("u.user_id=o.user_id", "u.user_id=o.order_id", "joins"),
        ("u.user_id=o.user_id", "u.user_id=u.user_id", "joins"),
        ("u.user_id=o.user_id", "u.user_id=o.user_id OR u.channel='广告'", "joins"),
        ("JOIN users u", "LEFT JOIN users u", "joins"),
        ("GROUP BY u.channel", "GROUP BY u.region", "dimension"),
        ("GROUP BY u.channel", "GROUP BY 1, o.status", "dimension"),
        ("GROUP BY u.channel", "GROUP BY 1 HAVING COUNT(*)>3", "extra_having"),
        ("GROUP BY u.channel", "GROUP BY 1 LIMIT 2", "rank"),
        ("GROUP BY u.channel", "GROUP BY 1 LIMIT 200 OFFSET 1", "joins"),
        ("SUM(o.paid_amount)", "SUM(DISTINCT o.paid_amount)", "measure"),
        ("SUM(o.paid_amount)", "ROUND(SUM(o.paid_amount),0)", "measure"),
        ("SUM(o.paid_amount)", "SUM(o.paid_amount) * 0", "measure"),
        (
            "SUM(o.paid_amount)",
            "SUM(CASE WHEN o.paid_amount>50 THEN o.paid_amount ELSE 0 END)",
            "measure",
        ),
        ("u.region='西部'", "u.region='西部' AND o.delivery_days<4", "extra_fact_WHERE"),
        ("WHERE", "JOIN campaigns c ON c.campaign_id=o.campaign_id WHERE", "tables"),
        ("GROUP BY u.channel", "GROUP BY 1 ORDER BY MAX(o.order_date)", "rank"),
    ],
)
def test_valid_sql_that_violates_an_obligation_is_rejected(contract, part, replacement, failure):
    altered = GOOD.replace(part, replacement)
    assert altered != GOOD and guard_sql(altered)
    issues = _issues(verify_sql(altered, contract))
    assert failure in issues


def test_diff_reports_dropped_requirements_and_not_aliases(contract):
    v1 = verify_sql(GOOD.replace("paid_amount", "wrong_amount"), contract)
    assert not v1.passed
    v2 = verify_sql(
        GOOD.replace("u.is_test=0 AND ", "").replace("GROUP BY u.channel", "GROUP BY u.region"),
        contract,
        v1,
    )
    changes = {d.clause: d for d in v2.changes}
    assert "剔除测试账号" in changes["WHERE"].lost
    assert "users.is_test = 0" in changes["WHERE"].removed
    assert "分组粒度" in changes["GROUP BY"].lost
    assert not changes["SELECT"].lost
    renamed = GOOD.replace("orders o ", "orders fact ").replace("o.", "fact.")
    assert not verify_sql(renamed, contract, verify_sql(GOOD, contract)).changes


def test_cte_projection_has_real_lineage_and_cannot_supply_decoy_filters(contract):
    clean = GOOD.replace("orders o", "fact o").replace(" AND o.status='paid'", "")
    cte = "WITH fact AS (SELECT user_id, order_date, paid_amount FROM orders WHERE status='paid') "
    assert verify_sql(cte + clean, contract).passed
    fake = "WITH unreferenced AS (SELECT user_id FROM users WHERE is_test=0) "
    assert not verify_sql(fake + GOOD.replace("u.is_test=0 AND ", ""), contract).passed
    assert not verify_sql(
        cte.replace("paid_amount", "delivery_days AS paid_amount") + clean, contract
    ).passed
    assert not verify_sql(
        cte.replace("paid_amount", "paid_amount*2 AS paid_amount") + clean, contract
    ).passed


def test_security_rejection_beats_semantic_advice(contract):
    with pytest.raises(GuardViolation) as rejection:
        verify_sql(GOOD.replace("o.paid_amount", "u.email"), contract)
    assert rejection.value.code == "private_column"


def test_left_join_on_cannot_discharge_fact_filter_or_change_refund_basis():
    data = ground("2025 年西部净 GMV", [])
    query = compile_sql(data.intent, data.context)
    c = compile_contract(data)
    assert verify_sql(query, c).passed
    altered = query.replace(" AND u.is_test = 0", "").replace("WHERE", "AND u.is_test = 0 WHERE")
    assert {"official", "extra_fact_ON"} <= _issues(verify_sql(altered, c))
    assert "joins" in _issues(verify_sql(query.replace("LEFT JOIN", "JOIN"), c))
    assert "period" in _issues(verify_sql(query.replace("o.order_date", "r.refund_date"), c))


def test_rank_needs_the_right_order_and_count():
    data = ground("2024 年各渠道实付 GMV 前2", [])
    q = compile_sql(data.intent, data.context)
    assert "DESC" in q and "LIMIT 2" in q
    for altered in (
        q.replace("DESC", "ASC"),
        q.replace("LIMIT 2", "LIMIT 3"),
        q.replace("ORDER BY 2", "ORDER BY 1"),
    ):
        assert "rank" in _issues(verify_sql(altered, compile_contract(data)))


def test_calendar_prefix_is_not_a_typo_and_scalar_cap_cannot_hide_a_group():
    from backend.contracts.expressions import invalid_calendar_literal

    assert not invalid_calendar_literal("2025-11")
    assert not invalid_calendar_literal("2024-02-29")
    for value in ("2025-13", "2025-04-31", "2025/12/31", "20250228"):
        assert invalid_calendar_literal(value)
    data = ground("2025年华东支付订单数", [])
    q, c = compile_sql(data.intent, data.context), compile_contract(data)
    assert verify_sql(q + " LIMIT 1", c).passed
    assert "rank" in _issues(verify_sql(q + " LIMIT 0", c))


def test_avg_of_nullable_predicate_loses_unmatched_orders():
    data = _binding(Intent(metric="full_refund_rate", dimension="区域"))
    query = compile_sql(data.intent, data.context)
    wrong = query.replace(
        "CASE WHEN r.amount >= o.paid_amount THEN 1 ELSE 0 END", "r.amount >= o.paid_amount"
    )
    assert wrong != query
    assert "measure" in _issues(verify_sql(wrong, compile_contract(data)))


@pytest.mark.parametrize("metric", sorted(SUPPORTED_METRICS))
def test_period_and_grain_drift_in_every_metric_family(metric):
    # Mutate bound plans across all time axes, including nested reductions.
    from sqlglot import exp, parse_one

    data = _binding(Intent(metric=metric, dimension="渠道", start="2024-01-01", end="2024-12-31"))
    contract = compile_contract(data)
    query = compile_sql(data.intent, data.context)
    valid = verify_sql(query, contract)
    assert valid.passed
    shifted = verify_sql(query.replace("2024-12-31", "2024-12-30"), contract, valid)
    assert "period" in _issues(shifted)
    assert any("时间窗" in change.lost for change in shifted.changes)
    tree = parse_one(query, read="sqlite")
    tree.set("group", None)
    tree.set("order", None)
    tree.set("expressions", [tree.expressions[-1]])
    collapsed = verify_sql(tree.sql(dialect="sqlite"), contract, valid)
    assert "dimension" in _issues(collapsed)
    assert any("分组粒度" in change.lost for change in collapsed.changes)
    if "users" in contract.required_tables:
        tree = parse_one(query, read="sqlite")
        official = next(e for e in tree.find_all(exp.EQ) if e.this.name == "is_test")
        official.replace(exp.EQ(this=official.this.copy(), expression=exp.Literal.number(1)))
        changed = verify_sql(tree.sql(dialect="sqlite"), contract, valid)
        assert "official" in _issues(changed)
        assert any("剔除测试账号" in change.lost for change in changed.changes)
