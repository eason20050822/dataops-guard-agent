"""Independent fixture QA, written after sealing the new bank.

Compare all 15 SQLite answer keys to arithmetic over public fact columns.
These checks never participate in inference, repair or scoring.
"""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from decimal import Decimal
from statistics import mean

from backend.agent.engine import Agent
from backend.agent.grounding import ground
from backend.agent.intent import Clarify
from backend.config import Settings
from backend.eval.real_llm import BANK
from backend.eval.scoring import same_rows
from backend.eval.v3.integrity import PROJECT, check_policy
from backend.eval.v3.judge import answers
from backend.eval.v3.study import prepare, questions
from backend.llm import LLMClient
from backend.warehouse import ensure_warehouse


def _key(intent):
    slots = asdict(intent)
    del slots["period"]  # normalized endpoints, not surface wording
    return slots


def test_no_reused_scope_or_extra_inputs_in_holdout(tmp_path):
    check_policy()
    agent = Agent(Settings(tmp_path), LLMClient(mode="local"))
    bank = questions()
    old = [r["question"] for r in json.loads(BANK.read_bytes())]
    old += json.loads((PROJECT / "backend/eval/field_questions.json").read_bytes())
    assert len(old) == 110
    scopes = []
    for text in old:
        try:
            scopes.append(_key(ground(text, []).intent))
        except Clarify:
            continue
    for q in bank[15:]:
        item = prepare(agent, q)
        assert item.resolved not in old
        scope = _key(ground(item.resolved, []).intent)
        assert scope not in scopes
        scopes.append(scope)
        if q.setup:
            assert item.contract.inherited and item.resolved != q.question


def _source(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        users = {
            r["user_id"]: r
            for r in db.execute(
                "SELECT user_id,region,channel,signup_date FROM users WHERE is_test=0"
            )
        }
        orders = [
            r
            for r in db.execute(
                "SELECT order_id,user_id,order_date,paid_amount,delivery_days FROM orders WHERE status='paid'"
            )
            if r["user_id"] in users
        ]
        items = db.execute("SELECT order_id,product_id,quantity FROM order_items").fetchall()
        products = dict(db.execute("SELECT product_id,category FROM products"))
        refunds = {
            r["order_id"]: r for r in db.execute("SELECT order_id,amount,refund_date FROM refunds")
        }
        tickets = db.execute(
            "SELECT order_id,category,created_at,resolution_hours FROM support_tickets"
        ).fetchall()
    return users, orders, items, products, refunds, tickets


def test_independent_arithmetic_on_all_fifteen_references(tmp_path):
    path = ensure_warehouse(tmp_path / "warehouse.sqlite3")
    target = answers(path, questions())
    users, orders, items, products, refunds, tickets = _source(path)
    by_order = {o["order_id"]: o for o in orders}
    categories = defaultdict(Counter)
    for item in items:
        categories[item["order_id"]][products[item["product_id"]]] += 1

    def user(o):
        return users[o["user_id"]]

    def amount(o):
        return Decimal(str(o["paid_amount"]))

    def returned(o):
        refund = refunds.get(o["order_id"])
        return Decimal(str(refund["amount"])) if refund else Decimal(0)

    def month(o):
        return o["order_date"][:7]

    def selected(first, last, *, region=None, channel=None, category=None):
        rows = [
            o
            for o in orders
            if first <= month(o) <= last
            and (not region or user(o)["region"] == region)
            and (not channel or user(o)["channel"] == channel)
            and (not category or categories[o["order_id"]][category])
        ]
        if category:
            assert sum(categories[o["order_id"]][category] for o in rows) > len(rows)
        return rows

    seen = set()

    def check(idx, matrix):
        ref = target[f"H{idx:02}"]
        assert same_rows(matrix, ref.values, ref.ordered), idx
        seen.add(idx)

    def groups(idx, rows, dimension, reducer):
        grouped = defaultdict(list)
        for o in rows:
            name = month(o) if dimension == "month" else user(o)[dimension]
            grouped[name].append(o)
        check(idx, [[k, float(reducer(v))] for k, v in sorted(grouped.items())])

    def rate(rows):
        return 100 * mean(o["order_id"] in refunds for o in rows)

    rows = selected("2024-07", "2024-09", region="华南", category="家居")
    groups(1, rows, "channel", lambda batch: sum(map(amount, batch)))
    rows = selected("2025-05", "2025-05", channel="广告", category="运动")
    groups(2, rows, "region", rate)
    check(3, [[len(selected("2024-11", "2024-11", region="西部", category="美妆"))]])
    units = Counter()
    for item in items:
        order = by_order.get(item["order_id"])
        if (
            order
            and "2025-04" <= month(order) <= "2025-06"
            and user(order)["channel"] == "推荐"
            and products[item["product_id"]] == "数码"
        ):
            units[month(order)] += item["quantity"]
    check(4, [[k, v] for k, v in sorted(units.items())])
    rows = selected("2025-09", "2025-09", region="华北", category="数码")
    check(5, [[mean(o["delivery_days"] for o in rows)]])

    paid_back = defaultdict(Decimal)
    for key, r in refunds.items():
        if key in by_order and r["refund_date"][:7] == "2024-12":
            customer = user(by_order[key])
            if customer["region"] == "华南":
                paid_back[customer["channel"]] += Decimal(str(r["amount"]))
    check(6, [[k, float(v)] for k, v in paid_back.items()])
    rows = selected("2025-02", "2025-02", region="华北", channel="社交")
    check(7, [[sum(amount(o) > 300 for o in rows)]])
    signups = Counter(p["region"] for p in users.values() if p["signup_date"] == "2024-02-29")
    check(8, [[k, v] for k, v in signups.items()])
    rows = selected("2025-07", "2025-09", region="西部")
    groups(
        9, [o for o in rows if returned(o) < amount(o)], "channel", lambda v: mean(map(amount, v))
    )
    delays = [
        t["resolution_hours"]
        for t in tickets
        if t["category"] == "物流催单"
        and t["order_id"] in by_order
        and "2025-01" <= t["created_at"][:7] <= "2025-03"
        and user(by_order[t["order_id"]])["region"] == "华东"
    ]
    check(10, [[mean(delays)]])

    rows = selected("2024-10", "2024-12", region="华南", channel="推荐")
    groups(11, rows, "month", lambda v: sum(amount(o) - returned(o) for o in v))
    rows = selected("2025-06", "2025-06", channel="广告")
    groups(12, [o for o in rows if returned(o) < amount(o)], "region", len)
    groups(13, selected("2025-04", "2025-06", region="西部"), "month", rate)
    rows = selected("2025-10", "2025-12", region="华北")
    buyers = defaultdict(set)
    for o in rows:
        buyers[user(o)["channel"]].add(o["user_id"])
    second = sorted(buyers, key=lambda k: (-len(buyers[k]), k))[1]
    check(14, [[float(sum(amount(o) for o in rows if user(o)["channel"] == second))]])
    active = {o["user_id"] for o in orders if month(o) == "2025-05"}
    cohort = defaultdict(list)
    for uid, person in users.items():
        if person["region"] == "华南" and person["signup_date"][:7] == "2025-04":
            cohort[person["channel"]].append(uid in active)
    check(15, [[k, 100 * mean(v)] for k, v in cohort.items()])
    assert seen == set(range(1, 16))
