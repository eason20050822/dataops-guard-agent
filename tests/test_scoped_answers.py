"""Scope regressions outside the fixed benchmark. Exercise the public agent on actual rows."""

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
from backend.warehouse.generator import PRODUCTS


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    return Agent(Settings(tmp_path_factory.mktemp("scope")), LLMClient(mode="local"))


@pytest.mark.parametrize(
    ("question", "metric", "rows"),
    [
        ("2025 Q4 华东退款率（按金额）", "refund_ratio", [{"金额退款率": 34.93}]),
        ("2025 Q4 华东订单退款率", "refund_rate", [{"退款率": 35.34}]),
        ("2025 Q4 华东每单平均实付金额", "aov", [{"客单价": 491.88}]),
        ("2025 Q4 华东平均每人实付金额", "arppu", [{"人均实付": 849.93}]),
        ("2025 Q4 华东所有有效订单的平均客单价", "valid_aov", [{"有效客单价": 484.31}]),
        ("2025 Q4 华东发生部分退款的支付订单数", "refund_orders", [{"退款单数": 39}]),
        ("2025 Q4 华东 E25Q4 退款率", "refund_rate", [{"退款率": 80.69}]),
        ("华东 AX17 N25Q4 批次的订单退款率", "refund_rate", [{"退款率": 8.77}]),
        ("2025 Q4 华东 AX-17 E25Q4 数码销量", "units", [{"销量": 466}]),
        ("2025 Q4 华东 AX17 销量", "units", [{"销量": 531}]),
        ("2025 Q4 华东降噪蓝牙耳机销量", "units", [{"销量": 531}]),
        ("2025 Q4 华东含 AX-17 的支付订单数", "order_count", [{"支付订单数": 523}]),
        ("2025 Q4 华东因质量问题退款金额", "refund_amount", [{"退款金额": 6980.97}]),
        ("2025 Q4 华东因履约延迟退款金额", "refund_amount", [{"退款金额": 186202.17}]),
        ("2025 Q4 华东物流催单工单数", "ticket_count", [{"工单数": 368}]),
        ("2025年10月华东按工单创建日看工单数", "ticket_count", [{"工单数": 126}]),
        ("2025年10月华东按下单日看工单数", "ticket_count", [{"工单数": 135}]),
        ("2025 Q4 只看广告的 ROI", "campaign_roi", [{"投入产出比": 4.42}]),
        ("2025 Q4 广告投入产出比", "campaign_roi", [{"投入产出比": 7.32}]),
        ("2025 Q4 华东退款率最低的是哪个月", "refund_rate", [{"月份": "2025-12", "退款率": 30.17}]),
        ("2025年华东哪个季度退款率最高", "refund_rate", [{"季度": "2025 Q4", "退款率": 35.34}]),
        (
            "2024年和2025年华东分别的净GMV",
            "net_gmv",
            [{"年份": "2024", "净GMV": 1495044.24}, {"年份": "2025", "净GMV": 1690119.32}],
        ),
        ("2025年华东双十一当天净 GMV", "net_gmv", [{"净GMV": 10843.03}]),
        ("截至2025年12月31日往前数90天华东净 GMV", "net_gmv", [{"净GMV": 379668.43}]),
        ("2025年华东近90天累计实付至少2000元的用户数", "high_value", [{"高价值客户数": 47}]),
    ],
)
def test_scope_drives_the_entire_agent_not_just_the_parser(agent, question, metric, rows):
    result = agent.ask(question, memory=False)
    assert result.status == "completed", result.message
    assert result.metric_id == metric
    assert result.rows == rows
    assert result.audit.decision == "allow"
    assert result.analysis.summary


@pytest.mark.parametrize(
    "q",
    [
        "除广告渠道外的GMV",
        "已付款但未退款的订单数",
        "取消订单数",
        "待支付订单数",
        "按订单数和金额看退款率",
        "部分退款率",
        "未全额退款订单数",
        "日均销售额",
        "复购用户数",
        "高价值客户的退款率",
        "新增用户的净 GMV",
        "订单实付低于 500 元且退款金额超过 50 元的订单数",
        "近90天高价值客户（累计实付至少2500元）",
        "近90天高价值客户（门槛2500元）",
        "近90天实付≥2000元的订单数",
        "P95 工单解决时长",
        "订单金额中位数",
        "退款订单的工单率",
        "按性别看 GMV",
        "按支付方式看交易额",
        "服装品类的销量",
        "华西净 GMV",
        "按品类看退款率为什么下降",
        "次日留存率",
        "按周汇总订单数",
        "双十一活动期净GMV",
        "E25Q5 退款率",
        "E25Q4和N25Q4销量",
        "AX17 与 HM-11 销量",
        "AX-50销量",
        "家居 AX17 销量",
        "退款原因为价格问题的退款金额",
        "工单类型为商家催付的工单数",
        "物流催单和商品咨询的工单数",
        "按工单创建日看工单率",
        "质量问题退款率",
        "按退款日统计GMV",
        "同比及环比净GMV",
        "订单退款率大于20%的区域",
        "履约延迟率按配送不超过7天",
        "超时率按配送>=7天",
    ],
)
def test_a_condition_that_cannot_be_kept_does_not_turn_into_a_broader_read(agent, q):
    result = agent.ask("2025年" + q, memory=False)
    assert result.status == "clarify", (q, result.sql, result.message)
    assert not result.rows and not result.sql and not result.drills
    assert result.audit.decision == "clarify"


@pytest.mark.parametrize("row", PRODUCTS, ids=[row[0] for row in PRODUCTS])
def test_each_product_name_and_both_forms_of_its_code_generate_one_filter(row):
    sku, name, *_ = row
    sql = set()
    for phrase in (sku, sku.replace("-", ""), "SKU " + sku, name):
        plan = ground(f"销售额 {phrase} 2025 年", [])
        assert plan.intent.sku == sku
        sql.add(compile_sql(plan.intent, plan.context))
    assert len(sql) == 1


@pytest.mark.parametrize("term,metric", [("UV", "visitors"), ("PV", "visits"), ("GMV", "paid_gmv")])
def test_measure_and_calendar_year_cannot_be_consumed_as_a_product(term, metric):
    for sep in ("", " "):
        plan = ground(f"{term}{sep}2025 年各月趋势", [])
        assert not plan.intent.sku
        assert plan.intent.metric == metric


def test_declared_batch_and_date_must_both_match(agent):
    answer = agent.ask("2024年华东E25Q4销量", memory=False)
    assert answer.status == "empty"
    assert "2024-01-01" in answer.sql and "E25Q4" in answer.sql
    assert not answer.rows


def test_one_order_is_counted_once_even_for_a_multiline_batch(agent, tmp_path):
    other_settings = Settings(tmp_path)
    build_warehouse(other_settings.warehouse, seed=73)
    for engine in (agent, Agent(other_settings, LLMClient(mode="local"))):
        with closing(sqlite3.connect(engine.warehouse)) as db:
            # Deliberately count DISTINCT order IDs on a flattened join. The
            # implementation uses correlated EXISTS instead.
            count, orders, refunds = db.execute("""
                SELECT COUNT(*),COUNT(DISTINCT o.order_id),COUNT(DISTINCT r.order_id)
                FROM orders o JOIN users u USING (user_id)
                JOIN order_items i ON i.order_id=o.order_id
                LEFT JOIN refunds r ON r.order_id=o.order_id
                WHERE u.is_test=0 AND o.status='paid' AND u.region='华东'
                  AND o.order_date BETWEEN '2025-10-01' AND '2025-12-31'
                  AND i.batch_no='N25Q4'
            """).fetchone()
        assert count > orders > refunds > 0
        result = engine.ask("华东 N25Q4 批次的退款率", memory=False)
        assert result.rows == [{"退款率": round(100 * refunds / orders, 2)}]
        assert "EXISTS" in result.sql and "每单计一次" in result.analysis.caveat
        assert "order_items" in result.tables


def test_scoped_prompts_expose_exact_public_filters_not_inferred_dates():
    item = ground("2025Q4 华东 AX17 E25Q4 退款率", [])
    assert all(s in item.prompt for s in ("AX-17", "E25Q4", "EXISTS", "每个订单仅计一次"))
    ticket = ground("按工单创建日看物流催单工单数", [])
    assert all(s in ticket.prompt for s in ("support_tickets.created_at", "物流催单"))
    assert "refunds.reason = '质量问题'" in ground("因为质量问题的退款金额", []).prompt


@pytest.mark.parametrize(
    "field,value",
    [
        ("batch", "N26Q1"),
        ("sku", "unknown"),
        ("reason", "价格问题"),
        ("ticket_type", "新类别"),
        ("ticket_date", 1),
        ("ticket_type", "物流催单"),
        ("reason", "无理由"),
    ],
)
def test_compiler_validates_typed_scopes_even_if_parser_is_bypassed(field, value):
    p = ground("支付订单数", [])
    with pytest.raises(Clarify):
        compile_sql(replace(p.intent, **{field: value}), p.context)


def test_explicit_comparison_preserves_the_requested_contribution(agent):
    national = agent.ask("2025 Q4 各渠道净GMV为什么下降", memory=False)
    assert national.drills[0].title == "渠道贡献"
    assert {row["渠道"] for row in national.drills[0].rows} == {"广告", "社交", "自然", "推荐"}
    assert round(sum(row["净额变化"] for row in national.drills[0].rows), 2) == -33610.51
    regional = agent.ask("2025 Q4 华东净GMV相比 Q3", memory=False)
    assert [row["净GMV"] for row in regional.rows] == [458087.80, 382137.53]


def test_last_signup_month_is_not_reported_as_no_retention(agent):
    last = agent.ask("2025年12月次月留存率", memory=False)
    assert last.status == "empty"
    assert "尚无完整次月" in last.message and "11 月" in last.analysis.summary
