"""Project the public schema from the same DDL used to generate the eight tables."""

import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from backend.warehouse import TABLES, stats
from backend.warehouse.schema import SCHEMA

TITLES = {
    "users": ("用户", "一人一行，渠道为首次获客渠道"),
    "orders": ("订单", "一单一行，已支付订单包含退款单"),
    "order_items": ("订单明细", "一单多行，连接前注意聚合粒度"),
    "products": ("商品", "每个 SKU 对应一个商品与品类"),
    "campaigns": ("营销活动", "每个活动的预算只能累计一次"),
    "refunds": ("退款", "每单至多一笔结算退款"),
    "support_tickets": ("客服工单", "每单至多一条合并工单"),
    "daily_traffic": ("流量日报", "日期、区域、渠道的聚合事实表，禁止与订单明细直接相连"),
}
DESCRIPTIONS = {
    "user_id": "用户编号",
    "signup_date": "注册日",
    "region": "地区",
    "channel": "渠道",
    "is_test": "测试用户标记，0 表示正式",
    "order_id": "订单编号",
    "order_date": "下单日",
    "status": "paid 已支付 / cancelled 已取消",
    "paid_amount": "订单实付元",
    "campaign_id": "活动编号",
    "delivery_days": "配送天数",
    "item_id": "明细编号",
    "product_id": "商品编号",
    "quantity": "件数",
    "unit_price": "单价元",
    "batch_no": "履约批次",
    "sku": "商品编码",
    "product_name": "商品名",
    "category": "类别",
    "unit_cost": "单位成本元",
    "name": "活动名",
    "start_date": "开始日",
    "end_date": "截止日",
    "spend": "活动支出元",
    "refund_id": "退款编号",
    "refund_date": "退款日",
    "amount": "退款金额元",
    "reason": "退款原因",
    "ticket_id": "工单编号",
    "created_at": "提单日",
    "resolution_hours": "结单时长，小时",
    "satisfaction": "满意度，1 到 5 分",
    "traffic_date": "自然日",
    "visits": "访问量",
    "visitors": "当日访客数",
    "conversions": "转化订单量",
}


@lru_cache(maxsize=1)
def metadata() -> dict[str, dict]:
    """Only known public fields can enter retrieval or the sample endpoint."""
    tables = {}
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        for name in TABLES:
            refs = {
                item[3]: f"{item[2]}.{item[4]}"
                for item in db.execute(f"PRAGMA foreign_key_list({name})")
            }
            fields = [
                {
                    "name": col,
                    "type": dtype,
                    "description": DESCRIPTIONS[col],
                    "primary": bool(pk),
                    "references": refs.get(col),
                }
                for _, col, dtype, _, _, pk in db.execute(f"PRAGMA table_info({name})")
                if col in DESCRIPTIONS
            ]
            tables[name] = {
                "name": name,
                "label": TITLES[name][0],
                "grain": TITLES[name][1],
                "columns": fields,
            }
    return tables


def linked_tables(names: list[str]) -> list[str]:
    """Complete FK paths via the order hub. Traffic has no unambiguous FK."""
    needed = set(names).intersection(TABLES)
    if "products" in needed and len(needed - {"daily_traffic"}) > 1:
        needed.add("order_items")
    if len(needed - {"daily_traffic", "products"}) > 1:
        needed.add("orders")
    return [name for name in TABLES if name in needed]


def prompt_schema(names: list[str]) -> str:
    return "\n".join(
        f"{name}({', '.join(_field(col) for col in metadata()[name]['columns'])})"
        f" | {TITLES[name][1]}"
        for name in names
    )


def _field(column: dict) -> str:
    fk = f"→{column['references']}" if column["references"] else ""
    pk = " PK" if column["primary"] else ""
    return f"{column['name']} {column['type']}{pk}{fk} {column['description']}"


def public_schema(path: Path) -> list[dict]:
    """Samples use the very same read path, policy and authorizer as user queries."""
    from backend.guardrails import execute_readonly

    counts = stats(path)
    result = []
    for name, table in metadata().items():
        fields = ", ".join(c["name"] for c in table["columns"])
        order = ", ".join(c["name"] for c in table["columns"] if c["primary"])
        sample = execute_readonly(path, f"SELECT {fields} FROM {name} ORDER BY {order} LIMIT 3")
        result.append({**table, "count": counts[name], "sample": sample})
    return result
