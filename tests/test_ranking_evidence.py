"""Exercise general measurement cues separately from the frozen ranking comparison."""

import pytest

from backend.agent.intent import SUPPORTED_METRICS, parse_intent
from backend.semantic_layer.catalog import all_metrics, retrieve
from backend.semantic_layer.facets import _PROFILES_SETS, _REFINEMENTS, _SIGNALS, cues


def test_profile_references_and_ranking_signals_are_consistent():
    assert set(_PROFILES_SETS) == SUPPORTED_METRICS
    for required, support in _PROFILES_SETS.values():
        assert required and required.isdisjoint(support)
        assert (required | support) <= set(_SIGNALS)
    for base, alternatives in _REFINEMENTS.items():
        assert base in SUPPORTED_METRICS and base not in alternatives
        assert alternatives <= SUPPORTED_METRICS


def test_all_registered_names_keep_their_own_metric_at_rank_one():
    for metric in all_metrics():
        for name in (metric.id, metric.title, *metric.aliases):
            assert retrieve(name, 1)[0].id == metric.id, name


@pytest.mark.parametrize(
    ("question", "first"),
    [
        ("2025 年实付 GMV，先别扣退款", "paid_gmv"),
        ("不扣退款的实收金额", "paid_gmv"),
        ("2025年付款收入扣掉退款之前有多少钱", "paid_gmv"),
        ("实付金额扣减退款后", "net_gmv"),
        ("平均每一笔订单花了多少钱", "aov"),
        ("每位付费买家平均实付多少", "arppu"),
        ("2025年华东退款率（按金额）", "refund_ratio"),
        ("统计退款金额占销售额的比例", "refund_ratio"),
        ("按天看订单退款率", "refund_rate"),
        ("给退过款的订单数是多少", "refund_orders"),
        ("华东工单总数", "ticket_count"),
        ("工单处理时间（平均）", "resolution"),
        ("给出平均工单评分", "satisfaction"),
        ("卖出去几件商品", "units"),
    ],
)
def test_units_and_qualifiers_change_the_top_document(question, first):
    ranked = retrieve(question, 47)
    assert ranked[0].id == first
    for item in ranked:
        assert 0 <= item.rrf <= round(2 / 61, 7)
        assert 0 <= item.facet_bonus <= 0.05
        assert 0 <= item.phrase_bonus <= 0.21
        assert item.score == pytest.approx(
            item.rrf + item.phrase_bonus + item.facet_bonus, abs=1e-7
        )


@pytest.mark.parametrize(
    ("qualifier", "expected"),
    [
        ("扣除退款前", "paid_gmv"),
        ("扣减退款之前", "paid_gmv"),
        ("尚未扣除退款", "paid_gmv"),
        ("扣除退款后", "net_gmv"),
        ("扣掉退款", "net_gmv"),
    ],
)
def test_negated_deduction_changes_literal_matching_and_intent_together(qualifier, expected):
    question = f"2025 Q4 华东 GMV {qualifier}"
    hits = retrieve(question, 12)
    assert hits[0].id == expected
    assert parse_intent(question, hits).metric == expected


def test_scope_of_negation_and_threshold_are_local():
    assert "net" not in cues("未扣除退款的实收金额")
    assert {"net", "refund"} <= cues("未扣除退款的实收金额和扣减部分退款的净收入")
    assert "high_spend" not in cues("12000元")
    assert "high_spend" not in cues("2000.5元")
