"""Exercises the public NL → metric context → governed SQLite path with hand-counted facts.

This deliberately uses neither the simulation seed nor the benchmark answers. The tiny
cohort makes test accounts, order fan-out, whole/partial refunds and cutoff dates visible.
"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from backend.agent.grounding import ground
from backend.agent.intent import Clarify, Intent, parse_intent
from backend.agent.planner import Context, compile_sql
from backend.guardrails import execute_readonly
from backend.models import Experience
from backend.semantic_layer.schema import linked_tables
from backend.warehouse.schema import SCHEMA, TABLES

WINDOW = "2025-10-03 至 2025-10-06"


@pytest.fixture(scope="module")
def ledger(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Five paid orders in the target window, a cancellation and a test account."""
    path = tmp_path_factory.mktemp("planner") / "mini.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.executescript("""
            INSERT INTO users VALUES
                (1,'2025-09-05','华东','自然',0,'x1','u1'),
                (2,'2025-09-15','西部','广告',0,'x2','u2'),
                (3,'2025-09-30','华东','自然',0,'x3','u3'),
                (4,'2025-09-15','华东','自然',1,'x4','u4'),
                (5,'2025-09-21','西部','推荐',0,'x5','u5'),
                (6,'2025-12-11','华东','社交',0,'x6','u6'),
                (7,'2024-01-31','华南','社交',0,'x7','u7');
            INSERT INTO campaigns VALUES
                (1,'秋季自然','自然','2025-10-01','2025-12-31',100),
                (2,'秋季投放','广告','2025-10-01','2025-12-31',200),
                (3,'上年社交','社交','2024-01-01','2024-03-31',75);
            INSERT INTO products VALUES
                (1,'AX-17','耳机','数码',100),
                (2,'HM-11','台灯','家居',80);
            INSERT INTO orders VALUES
                (1,1,'2025-10-03','paid',1200,1,7),
                (2,1,'2025-10-05','paid',800,1,8),
                (3,2,'2025-10-04','paid',1500,2,10),
                (4,2,'2025-10-06','paid',400,2,5),
                (5,3,'2025-10-05','paid',500,1,1),
                (6,2,'2025-10-02','paid',100,2,5),
                (7,1,'2025-10-05','cancelled',0,1,0),
                (8,4,'2025-10-03','paid',9999,1,9),
                (9,7,'2024-02-29','paid',200,3,2);
            INSERT INTO order_items VALUES
                (1,1,1,2,500,'A'),(2,1,2,1,200,'A'),(3,2,2,4,200,'A'),
                (4,3,1,3,500,'B'),(5,4,2,2,200,'B'),(6,5,1,1,500,'A'),
                (7,6,2,1,100,'B'),(8,8,2,1,9999,'A'),(9,9,2,1,200,'C');
            INSERT INTO refunds VALUES
                (1,2,'2025-10-12',300,'履约延迟'),
                (2,3,'2025-10-14',1500,'履约延迟'),
                (3,5,'2025-10-07',500,'质量问题'),
                (4,8,'2025-10-05',9999,'质量问题');
            INSERT INTO support_tickets VALUES
                (1,1,'2025-10-05','物流催单',4,5),
                (2,4,'2025-10-09','售后退款',8,1),
                (3,8,'2025-10-04','物流催单',100,1);
            INSERT INTO daily_traffic VALUES
                ('2025-10-03','华东','自然',100,40,4),
                ('2025-10-04','西部','广告',20,10,5),
                ('2025-10-01','华东','广告',0,0,0);
        """)
    return path


def execute(ledger: Path, question: str) -> list[dict]:
    data = ground(question, [])
    assert data.intent
    return execute_readonly(ledger, compile_sql(data.intent, data.context))


# All amounts are easy to recompute on paper. Gross 4400, full refunds 2000,
# partial refunds 300. Of the two customers with valid orders, one bought twice.
@pytest.mark.parametrize(
    ("metric", "question", "answer"),
    [
        ("paid_gmv", "实付 GMV", 4400),
        ("valid_gmv", "有效 GMV", 2400),
        ("net_gmv", "净 GMV", 2100),
        ("order_count", "支付订单数", 5),
        ("buyers", "付费用户数", 3),
        ("aov", "客单价", 880),
        ("arppu", "付费用户人均实付", 1466.67),
        ("refund_amount", "退款金额", 2300),
        ("refund_orders", "退款订单数", 3),
        ("refund_rate", "订单退款率", 60),
        ("refund_ratio", "金额退款率", 52.27),
        ("full_refunds", "全额退款订单数", 2),
        ("full_refund_rate", "全额退款率", 40),
        ("valid_orders", "有效订单数", 3),
        ("valid_aov", "有效客单价", 800),
        ("repeat_rate", "复购率", 50),
        ("shipping_delay", "履约延迟率", 40),
        ("avg_delivery", "平均配送天数", 6.2),
        ("cancel_rate", "订单取消率", 16.67),
        ("ticket_count", "客服工单数", 2),
        ("resolution", "平均工单解决时长", 6),
        ("satisfaction", "工单满意度", 3),
        ("ticket_rate", "工单率", 40),
        ("units", "商品销量", 13),
        ("item_gmv", "商品销售额", 4400),
        ("gross_profit", "商品毛利", 3240),
        ("margin_rate", "商品毛利率", 73.64),
        ("visits", "访问量", 120),
        ("visitors", "日访客人次", 50),
        ("traffic_orders", "流量转化订单数", 9),
        ("conversion", "流量转化率", 18),
    ],
)
def test_metric_contract(ledger: Path, metric: str, question: str, answer: float):
    data = ground(f"{WINDOW}的{question}是多少？", [])
    assert data.intent and data.intent.metric == metric
    assert data.evidence[0].id == metric
    assert metric in data.context.rules
    rows = execute_readonly(ledger, compile_sql(data.intent, data.context))
    assert len(rows) == 1 and len(rows[0]) == 1
    assert next(iter(rows[0].values())) == pytest.approx(answer, abs=0.0001)


def test_customer_windows_and_censoring(ledger: Path):
    # User 1 paid exactly 2000 on/after Oct 3. User 2 paid 1900 plus 100 on Oct 2.
    assert execute(ledger, "近90天高价值客户数") == [{"高价值客户数": 1}]
    assert execute(ledger, "2025年9月新注册用户数") == [{"新增用户数": 4}]
    assert execute(ledger, "2025年9月次月留存率") == [{"次月留存率": 75}]
    assert execute(ledger, "2025年按月看次月留存率") == [{"月份": "2025-09", "次月留存率": 75}]
    assert execute(ledger, "2024年1月次月留存率") == [{"次月留存率": 100}]


def test_campaign_spend_is_counted_once_per_campaign(ledger: Path):
    assert execute(ledger, "2025 Q4 营销活动支出") == [{"活动支出": 300}]
    assert execute(ledger, "2025 Q4 广告投入产出比") == [{"投入产出比": 15}]
    assert execute(ledger, "2025 Q4 按渠道分析投产比") == [
        {"渠道": "自然", "投入产出比": 25},
        {"渠道": "广告", "投入产出比": 10},
    ]


def test_dimensions_do_not_turn_order_amounts_into_item_duplication(ledger: Path):
    assert execute(ledger, f"{WINDOW}按品类看销售额") == [
        {"品类": "数码", "商品销售额": 3000},
        {"品类": "家居", "商品销售额": 1400},
    ]
    assert execute(ledger, f"{WINDOW}华东渠道为自然的数码产品销量") == [{"销量": 3}]
    assert execute(ledger, f"{WINDOW}西部 AX-17 商品销售额") == [{"商品销售额": 1500}]
    assert execute(ledger, f"{WINDOW}按退款原因看退款金额") == [
        {"原因": "履约延迟", "退款金额": 1800},
        {"原因": "质量问题", "退款金额": 500},
    ]
    assert execute(ledger, f"{WINDOW}按工单类型看满意度") == [
        {"工单类型": "物流催单", "满意度": 5},
        {"工单类型": "售后退款", "满意度": 1},
    ]


def test_top_n_order_and_tie_break(ledger: Path):
    assert execute(ledger, f"{WINDOW}商品销量 TOP 1") == [{"商品": "台灯", "销量": 7}]
    assert execute(ledger, f"{WINDOW}商品销量最低的是哪个") == [{"商品": "耳机", "销量": 6}]
    assert execute(ledger, f"{WINDOW}按月份看支付订单数") == [{"月份": "2025-10", "支付订单数": 5}]
    # Ties are broken by the dimension value, not scan order.
    rows = execute(ledger, f"{WINDOW}按工单类型看工单数")
    assert [row["工单类型"] for row in rows] == sorted(["物流催单", "售后退款"])


def test_fact_grain_and_empty_denominators(ledger: Path):
    assert execute(ledger, "2025-10-01 转化率") == [{"转化率": None}]
    assert execute(ledger, "2025-10-01 支付订单数") == [{"支付订单数": 0}]
    assert execute(ledger, "2025-10-01 复购率") == [{"复购率": None}]
    assert execute(ledger, "2024-02-29 实付 GMV") == [{"实付GMV": 200}]
    assert execute(ledger, "2025年华东广告渠道访问量") == [{"访问量": 0}]


@pytest.mark.parametrize(
    ("time", "start", "end"),
    [
        ("2024年2月", "2024-02-01", "2024-02-29"),
        ("2025年2月", "2025-02-01", "2025-02-28"),
        ("2024年上半年", "2024-01-01", "2024-06-30"),
        ("2025年下半年", "2025-07-01", "2025-12-31"),
        ("2025 Q2", "2025-04-01", "2025-06-30"),
        ("去年第四季度", "2024-10-01", "2024-12-31"),
        ("本季度", "2025-10-01", "2025-12-31"),
        ("上季度", "2025-07-01", "2025-09-30"),
        ("本月", "2025-12-01", "2025-12-31"),
        ("上月", "2025-11-01", "2025-11-30"),
        ("近1天", "2025-12-31", "2025-12-31"),
        ("近90天", "2025-10-03", "2025-12-31"),
        ("近731天", "2024-01-01", "2025-12-31"),
        ("2024年到2025年", "2024-01-01", "2025-12-31"),
        ("2024年2月29日", "2024-02-29", "2024-02-29"),
        ("2024-12-31至2025-01-01", "2024-12-31", "2025-01-01"),
    ],
)
def test_calendar_is_frozen_and_inclusive(time: str, start: str, end: str):
    i = parse_intent(f"{time}的净 GMV")
    assert (i.start, i.end) == (start, end)


@pytest.mark.parametrize(
    "query",
    [
        "2026 年实付 GMV",
        "2025 年 13 月实付 GMV",
        "2025年2月29日实付GMV",
        "2025年Q5有效订单数",
        "近0天订单数",
        "近732天支付订单数",
        "2024年近367天订单数",
        "2025-12-31到2025-01-01退款率",
        "近30天高价值客户",
        "工单首次响应时长",
        "AX-99 销量",
        "2025 Q4 华东按区域看广告投产比",
        "2025年11月营销支出",
        "按月看营销支出",
        "按月份看高价值客户",
        "按品类看复购率",
        "2025年销量为什么下滑",
        "2025年华东数码商品退款率",
    ],
)
def test_invalid_or_unsupported_scope_requires_clarification(query: str):
    with pytest.raises(Clarify):
        data = ground(query, [])
        compile_sql(data.intent, data.context)


@pytest.mark.parametrize(
    ("question", "tables"),
    [
        ("按月看用户注册数", {"users"}),
        ("2025年各地区访客人次", {"daily_traffic"}),
        ("2024年每月订单量", {"orders", "users"}),
        ("按渠道看有效客单价", {"orders", "users", "refunds"}),
        ("按活动看工单满意度", {"orders", "users", "support_tickets", "campaigns"}),
        ("按渠道看商品毛利", {"orders", "users", "order_items", "products"}),
        ("按渠道看投产比", {"orders", "users", "campaigns"}),
        ("华东净 GMV 为什么下滑", {"orders", "users", "refunds", "order_items", "products"}),
    ],
)
def test_prompt_projects_only_requested_sources(question: str, tables: set[str]):
    data = ground(question, [])
    assert set(data.context.tables) == tables
    assert not any(name in data.prompt.lower() for name in ("phone", "email"))
    assert all((name + "(" in data.prompt) == (name in tables) for name in TABLES)


def test_joins_complete_paths_without_cartesian_traffic():
    assert set(linked_tables(["users", "products"])) == {
        "users",
        "orders",
        "order_items",
        "products",
    }
    assert set(linked_tables(["daily_traffic", "products"])) == {"daily_traffic", "products"}
    assert set(linked_tables(["refunds", "support_tickets"])) == {
        "orders",
        "refunds",
        "support_tickets",
    }


def test_context_and_missing_tables_fail_closed():
    question = "2025 年按渠道看复购率"
    enriched = ground(question, [])
    direct = ground(question, [], variant="direct")
    schema = ground(question, [], variant="schema")
    assert not schema.context.rules and not direct.context.rules
    assert set(direct.context.tables) == set(TABLES)
    assert enriched.context.tables == schema.context.tables
    assert 0 < schema.tokens < schema.full_tokens
    assert {"repeat_rate", "valid_orders"} <= enriched.context.rules
    with pytest.raises(Clarify):
        compile_sql(enriched.intent, replace(enriched.context, tables=("users", "orders")))
    with pytest.raises(Clarify):
        compile_sql(Intent("shipping_delay"), Context(tuple(TABLES), frozenset()))
    with pytest.raises(Clarify):
        compile_sql(Intent("high_value"), Context(tuple(TABLES), frozenset()))


@pytest.mark.parametrize(
    "changes",
    [
        {"region": "不存在"},
        {"channel": "渠道X"},
        {"sku": "AX-00"},
        {"category": "美食"},
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"dimension": "不存在"},
        {"start": "2025-07-01 00:00:00"},
        {"end": "2025-02-30"},
    ],
)
def test_programmatic_intents_cannot_skip_slot_validation(changes: dict):
    context = Context(tuple(TABLES), frozenset({"units"}))
    with pytest.raises(ValueError):
        compile_sql(Intent("units", **changes), context)


def test_memory_is_sql_only_in_model_context():
    memory = Experience(
        id="sample",
        question="internal question",
        sql="SELECT COUNT(*) AS n FROM orders LIMIT 200",
        note="confidential user note",
        kind="like",
        created_at="2025-12-01",
        score=1,
    )
    prompt = ground("2025年支付订单数", [memory]).prompt
    assert memory.sql in prompt
    assert memory.note not in prompt and memory.question not in prompt
    assert (
        memory.sql
        not in ground("2025年支付订单数", [memory.model_copy(update={"score": 0.1})]).prompt
    )


def test_attribution_binds_cohort_and_batch_rules():
    result = ground("为什么 2025 Q4 华东净 GMV 环比下滑？", [])
    assert result.intent and result.intent.attribution
    assert result.intent.comparison == "环比"
    assert result.intent.region == "华东"
    assert {"net_gmv", "attribution", "batch_attribution", "refund_rate"} <= result.context.rules


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2025 年有效的 GMV", "valid_gmv"),
        ("有效订单客单价", "valid_aov"),
        ("2025年退款金额占实付金额的比例", "refund_ratio"),
        ("2025年华东数码GMV", "item_gmv"),
    ],
)
def test_complete_terms_override_broader_phrases(question: str, expected: str):
    data = ground(question, [])
    assert data.intent and data.intent.metric == expected
    assert data.evidence[0].id == expected


def test_dimensions_and_filters_remain_distinct(ledger: Path):
    assert execute(ledger, f"{WINDOW}华东地区的实付 GMV") == [{"实付GMV": 2500}]
    assert execute(ledger, f"{WINDOW}广告渠道的订单数") == [{"支付订单数": 2}]
    assert execute(ledger, f"{WINDOW}按活动看订单数") == [
        {"活动": "秋季自然", "支付订单数": 3},
        {"活动": "秋季投放", "支付订单数": 2},
    ]
    assert execute(ledger, f"{WINDOW}渠道订单量") == [
        {"渠道": "自然", "支付订单数": 3},
        {"渠道": "广告", "支付订单数": 2},
    ]
    assert parse_intent("2025年销售额走势").dimension == "月份"
    assert parse_intent("2025年次月留存率").dimension == "月份"
    scope = parse_intent("2025年华东自然渠道数码AX-17销量").scope
    assert all(name in scope for name in ("2025", "华东", "自然", "数码", "AX-17"))


@pytest.mark.parametrize(
    ("query", "id"),
    [
        ("2024年到2025年按季度看订单数同比", "yoy"),
        ("2025年净 GMV 按月环比", "mom"),
    ],
)
def test_calendar_comparisons_include_relevant_rule(query: str, id: str):
    data = ground(query, [])
    assert data.intent and not data.intent.attribution
    assert id in data.context.rules


@pytest.mark.parametrize(
    "question",
    [
        "这个季度情况如何",
        "2025年10月1日、2025年10月3日和2025年10月5日订单量",
        "2024年全部订单数，2025年季度销售额",
        "2025年Q1、Q3支付订单数",
        "2025年华东、华南订单量对比",
        "2025年复购率同比",
    ],
)
def test_unsupported_multi_scope_never_returns_an_unrelated_scalar(question: str):
    try:
        data = ground(question, [])
        sql = compile_sql(data.intent, data.context)
    except Clarify:
        return
    # A future planner may implement the comparison. It must expose the groups
    # or explicit time-relative comparison rather than silently aggregating them.
    assert data.intent.dimension or data.intent.comparison
    assert sql


def test_unknown_intents_and_slots():
    context = Context(tuple(TABLES), frozenset())
    with pytest.raises(Clarify):
        ground("请帮忙看看", [])
    unknown = ground("请帮忙看看", [], allow_unknown=True)
    assert unknown.intent is None and not unknown.evidence
    assert "phone" not in unknown.prompt and "email" not in unknown.prompt
    with pytest.raises(Clarify):
        compile_sql(Intent("made_up_metric"), context)
    with pytest.raises(ValueError):
        compile_sql(Intent("units", start="20251003"), context)
    with pytest.raises(Clarify):
        compile_sql(Intent("repeat_rate", sku="AX-17"), context)


@pytest.mark.parametrize("question", ["2025年按渠道看投产比", "2025年流量转化率"])
def test_unannotated_ablation_sql_still_obeys_readonly_budget(ledger: Path, question: str):
    for variant in ("direct", "schema"):
        data = ground(question, [], variant=variant)
        assert not data.context.rules
        assert execute_readonly(ledger, compile_sql(data.intent, data.context))


def test_refund_type_and_settlement_are_explicitly_different(ledger: Path):
    assert execute(ledger, f"{WINDOW}全额退款金额") == [{"退款金额": 2000}]
    assert execute(ledger, f"{WINDOW}部分退款金额") == [{"退款金额": 300}]
    # One full and one partial refund were settled after the selected order window.
    assert execute(ledger, "2025-10-07至2025-10-12按退款日统计退款金额") == [{"退款金额": 800}]
    assert execute(ledger, "2025-10-07至2025-10-12按退款日统计部分退款单数") == [{"退款单数": 1}]
    data = ground("按退款日统计部分退款金额", [])
    assert (
        "refunds.refund_date" in data.prompt
        and "refunds.amount < orders.paid_amount" in data.prompt
    )
    assert "部分退款" in data.intent.scope and "按退款日" in data.intent.scope


def test_zero_conversion_budget_is_included_only_once(ledger: Path, tmp_path):
    import shutil

    copy = tmp_path / "cohort.sqlite"
    shutil.copyfile(ledger, copy)
    with closing(sqlite3.connect(copy)) as db, db:
        db.execute("INSERT INTO campaigns VALUES (4,'零成交','自然','2025-10-01','2025-12-31',100)")
    assert execute(copy, "2025Q4 广告投入产出比") == [{"投入产出比": 11.25}]
    assert {"活动": "零成交", "投入产出比": 0} in execute(copy, "2025Q4 按活动看广告投入产出比")


def test_default_cohort_is_identical_for_both_baselines(ledger: Path):
    for variant in ("direct", "schema"):
        data = ground(f"{WINDOW}实付GMV", [], variant=variant)
        assert execute_readonly(ledger, compile_sql(data.intent, data.context)) == [
            {"实付GMV": 4400}
        ]


@pytest.mark.parametrize(
    "query",
    [
        "不含华南的订单数",
        "剔除广告渠道订单数",
        "华东以外的 GMV",
        "2025 年按渠道和地区统计销售额",
        "2025年上海市的有效GMV",
        "2025年AX-17与HM-11的销量",
        "2025年有效GMV与净GMV的差额",
        "2025年逐日看净GMV",
        "近 90 天实付超过 3,000 元的用户数",
        "按退款日看净GMV",
        "2025年只看测试用户的销售额",
        "2025 年销量前 300 的商品",
    ],
)
def test_unsupported_scopes_are_never_silently_dropped(query):
    with pytest.raises(Clarify):
        ground(query, [])


@pytest.mark.parametrize(
    ("query", "metric", "dimension", "region", "channel", "limit", "ascending"),
    [
        ("华东地区的各渠道销售额", "paid_gmv", "渠道", "华东", "", 200, False),
        ("2025年推荐一下产品销量前5名", "units", "商品", "", "", 5, False),
        ("2025年推荐渠道产品销量前三名", "units", "商品", "", "推荐", 3, False),
        ("订单总额最高的3个地区", "paid_gmv", "区域", "", "", 3, False),
        ("按地区看订单量从低到高排列", "order_count", "区域", "", "", 200, True),
        ("近 90 天实付 ≥2,000 元的用户数", "high_value", "", "", "", 200, False),
        ("2025 年去掉全额退款的营业额", "valid_gmv", "", "", "", 200, False),
        ("最近三个自然月订单数", "order_count", "", "", "", 200, False),
    ],
)
def test_focused_grouping_ranking_and_metric_intents(
    query, metric, dimension, region, channel, limit, ascending
):
    i = ground(query, []).intent
    assert (i.metric, i.dimension, i.region, i.channel, i.limit, i.ascending) == (
        metric,
        dimension,
        region,
        channel,
        limit,
        ascending,
    )


def test_complete_names_of_all_supported_measures_resolve_and_compile():
    from backend.agent.intent import SUPPORTED_METRICS
    from backend.semantic_layer.catalog import by_id

    for key in sorted(SUPPORTED_METRICS):
        item = by_id(key)
        for phrase in [item.title, *item.aliases]:
            data = ground(phrase, [])
            assert data.intent.metric == key, phrase
            assert compile_sql(data.intent, data.context)
