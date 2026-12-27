"""Semantic retrieval checks independent of the SQL benchmark and the planner."""

import json
import re
from unittest.mock import Mock

import pytest

from backend.models import Match
from backend.semantic_layer import catalog
from backend.semantic_layer.catalog import all_metrics, by_id, retrieve
from backend.semantic_layer.schema import metadata
from backend.semantic_layer.search import HybridIndex


def test_catalog_sources_match_public_schema():
    catalog = all_metrics()
    assert len({item.id for item in catalog}) == len(catalog) >= 35
    assert len({item.title for item in catalog}) == len(catalog)
    schema = metadata()
    assert {table for item in catalog for table in item.tables} == set(schema)
    for item in catalog:
        assert re.fullmatch("[a-z_]+", item.id)
        assert item.category and item.definition and item.formula and item.pitfall
        assert len(item.aliases) == len(set(item.aliases)) > 0
        assert len(item.tables) == len(set(item.tables)) > 0
        for table, column in re.findall(r"([a-z_]+)\.([a-z_]+)", item.model_dump_json()):
            assert table in item.tables
            assert column in {col["name"] for col in schema[table]["columns"]}


def test_every_identifier_title_and_declared_alias_is_retrievable():
    for item in all_metrics():
        for text in (item.id, item.title, *item.aliases):
            hits = retrieve(text, k=1)
            assert hits and hits[0].id == item.id, (item.id, text, hits)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("各区域支付 GMV", "paid_gmv"),
        ("净ＧＭＶ环比变动", "net_gmv"),
        ("各地区有效的 GmV", "valid_gmv"),
        ("剔除全额退款后的 GMV", "valid_gmv"),
        ("全额退款订单占比是多少", "full_refund_rate"),
        ("全额退款单量在上半年有多大", "full_refunds"),
        ("退款金额占实付金额的比例", "refund_ratio"),
        ("华东订单退货率飙升的原因", "refund_rate"),
        ("按原因拆解各地区的退款金额", "refund_amount"),
        ("有效订单的客单价", "valid_aov"),
        ("看一下各区的有效订单数", "valid_orders"),
        ("用户重复购买率的季度趋势", "repeat_rate"),
        ("新注册用户次月留存", "retention"),
        ("按用户来源看新注册用户数", "new_users"),
        ("滚动 90 天实付 ≥ 2,000 元的人数", "high_value"),
        ("近九十天实付满两千的客户", "high_value"),
        ("按月看每个渠道的付费用户数", "buyers"),
        ("广告渠道的投产比", "campaign_roi"),
        ("渠道 rOaS 排名", "campaign_roi"),
        ("按品类统计商品销售收入", "item_gmv"),
        ("哪些 SKU 的商品毛利率较高", "margin_rate"),
        ("分商品统计销售毛利", "gross_profit"),
        ("物流催单的工单平均处理时长", "resolution"),
        ("下单后物流延迟率如何", "shipping_delay"),
        ("按访客量看流量转化率", "conversion"),
        ("每天日访客人次的波动", "visitors"),
        ("按地区看访问次数", "visits"),
        ("年末各渠道投放费用", "campaign_spend"),
    ],
)
def test_compound_terms_are_not_shadowed_by_their_substrings(question, expected):
    hits = retrieve(question)
    assert hits and isinstance(hits[0], Match)
    assert hits[0].id == expected
    assert hits == retrieve(question)
    assert hits == sorted(hits, key=lambda h: (-h.score, -h.cosine, h.id))
    assert len(hits) == len({hit.id for hit in hits}) <= 4
    assert all(hit.bm25 >= 0 and 0 <= hit.cosine <= 1 for hit in hits)


def test_explicit_multiple_metrics_and_analysis_rules_can_coexist():
    assert {h.id for h in retrieve("有效 GMV 与 GMV 的差距", 2)} == {"valid_gmv", "paid_gmv"}
    hits = retrieve("按批次下钻净 GMV 的下滑原因", 3)
    assert hits[0].id == "net_gmv"
    assert {h.id for h in hits} == {"net_gmv", "attribution", "batch_attribution"}
    assert [h.id for h in retrieve("按用户来源看次月留存", 2)] == ["retention", "channel_scope"]


def test_curated_business_boundaries_are_explicit():
    assert "部分退款" in by_id("valid_gmv").definition
    assert "COALESCE" in by_id("net_gmv").formula
    assert "有效单数 >= 2" in by_id("repeat_rate").formula
    assert "2025-10-03" in by_id("high_value").formula
    assert ">= 2000" in by_id("high_value").formula
    assert "delivery_days > 7" in by_id("shipping_delay").formula
    assert "SUM(daily_traffic.visitors)" in by_id("conversion").formula
    assert "次月" in by_id("retention").definition


def test_no_shared_mutable_state_is_exposed_to_callers():
    original = by_id("net_gmv")
    copies = [by_id("net_gmv"), retrieve("净GMV")[0], *all_metrics()]
    for item in copies:
        item.tables.clear()
        item.aliases.clear()
        item.title = "本次调用的临时值"
    assert by_id("net_gmv") == original
    assert retrieve("净GMV")[0].title == original.title
    with pytest.raises(KeyError):
        by_id("missing_metric")


def test_sparse_concept_vector_can_recall_without_shared_words():
    index = HybridIndex({"delivery": "配送", "refund": "退款"})
    hit = index.search("物流", k=1)[0]
    assert hit.key == "delivery"
    assert hit.bm25 == 0 and hit.cosine > 0
    assert hit.score == round(1 / 61, 7)
    exact = index.search("配送", k=1)[0]
    assert exact.bm25 > 0 and exact.cosine == 1
    assert exact.score == round(2 / 61, 7)


def test_blank_unknown_and_nonpositive_limits():
    assert retrieve(" \t ") == []
    assert retrieve("xyloquv") == []  # UV should not match inside a larger word.
    assert retrieve("GMV", 0) == []
    assert retrieve("GMV", -1) == []
    assert len(retrieve("GMV", 1000)) <= len(all_metrics())


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({}, "Duplicate metric id"),
        ({"id": "invalid", "tables": ["unknown"]}, "Unknown source table"),
        ({"id": "invalid", "aliases": ["  "]}, "Empty title or alias"),
    ],
)
def test_invalid_business_metadata_fails_at_load_time(monkeypatch, changes, error):
    base = by_id("buyers").model_dump()
    source = Mock()
    source.read_text.return_value = json.dumps([base, {**base, **changes}])
    monkeypatch.setattr(catalog, "_SOURCE", source)
    # Exercise the cold loader without disturbing the shared immutable index.
    with pytest.raises(ValueError, match=error):
        catalog._load.__wrapped__()


def test_currency_threshold_is_not_a_prefix_of_another_amount():
    for amount in ("20,000", "2000.50"):
        assert retrieve(f"近90天实付达到{amount}元")[0].id != "high_value"
