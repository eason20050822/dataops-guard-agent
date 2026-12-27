"""Reconcile numeric claims and source links without pinning entire Markdown documents."""

import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from backend.agent.engine import Agent
from backend.config import Settings
from backend.llm import LLMClient

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend/public/data"
DOCS = ROOT / "docs"
README = ROOT / "README.md"
PLAYBOOK = DOCS / "INTERVIEW_PLAYBOOK.md"
TOUR = DOCS / "DEMO_SCRIPT.md"
GUIDE = DOCS / "ARCHITECTURE_AND_WALKTHROUGH.md"


def _read(path):
    # Parse the original monetary literals directly, with no float round trip.
    return json.loads(path.read_text("utf8"), parse_float=Decimal)


@pytest.fixture(scope="module")
def report():
    return _read(ROOT / "backend/eval/results.json")


@pytest.fixture(scope="module")
def demo():
    return _read(PUBLIC / "demo.json")


def _together(path, *values):
    """Find ordered facts in one paragraph or table row, ignoring Markdown emphasis."""
    text = re.sub(r"[,*`]", "", path.read_text("utf8").replace("−", "-"))
    text = re.sub(r"(?<=\d)[ \t]*/[ \t]*(?=\d)", "/", text)
    text = re.sub(r"(?<=[^|\n])\n(?=[^|#\n])", " ", text)
    fields = [rf"(?<!\d){re.escape(str(value))}(?!\d)" for value in values]
    found = re.search(".*?".join(fields), text)
    assert found, f"Expected supporting values {values} in {path.name}"


def _rate(rate):
    return f"{rate['passed']}/{rate['total']}"


def _full(report, case):
    return next(c["outcomes"]["full"] for c in report["cases"] if c["id"] == case)


def test_published_console_uses_the_same_warehouse_and_cases(report, demo):
    assert _read(PUBLIC / "eval.json") == report
    warehouse = report["warehouse"]
    assert {t["name"]: t["count"] for t in demo["schema"]} == warehouse["tables"]
    assert sum(warehouse["tables"].values()) == demo["health"]["rows"] == warehouse["rows"]
    assert len(demo["metrics"]) == demo["health"]["metrics"] == warehouse["metric_count"]
    for table, count in warehouse["tables"].items():
        _together(GUIDE, table, count)
    cases = {c["id"]: c for c in report["cases"] if c["category"] != "memory"}
    recordings = [*demo["examples"], *_read(PUBLIC / "library.json"), *demo["attacks"]]
    indexed = {r["id"]: r for r in recordings if r["id"] in cases}
    assert indexed.keys() == cases.keys()
    for key, case in cases.items():
        assert indexed[key]["question"] == case["question"]
        run = indexed[key]["run"]
        outcome = case["outcomes"]["full"]
        assert run["status"] == outcome["status"]
        if case["category"] == "security":
            assert run["audit"]["layer"] == outcome["layer"] == case["layer"]
            assert run["audit"]["code"] == outcome["code"]
            assert not (run["rows"] or run["sql"] or run["drills"])
        else:
            # Public previews can be sorted or cut short. Retain duplicate multiplicities.
            assert run["sql"] == outcome["sql"] and len(run["rows"]) == outcome["actual_count"]
            rows = Counter(tuple(r[k] for k in outcome["actual_columns"]) for r in run["rows"])
            assert Counter(map(tuple, outcome["actual"])) <= rows, key


def test_interview_scores_compare_the_same_denominators(report):
    architectures = {a["id"]: a for a in report["architectures"]}
    full = architectures["full"]
    for result in (*report["history"], full):
        values = [_rate(result[k]) for k in ("ex", "semantic", "attribution", "security")]
        _together(PLAYBOOK, result.get("version", report["version"]), *values)
    _together(README, *(_rate(row["ex"]) for row in report["history"]))
    for key in ("semantic", "attribution", "security", "repair"):
        _together(README, _rate(full[key]))
    _together(PLAYBOOK, *(_rate(v["both"]) for v in report["memory"]["curve"]))
    m08 = _full(report, "M08")
    totals = [sum(r["高价值客户数"] for r in m08[k]) for k in ("preview", "secondary_preview")]
    _together(PLAYBOOK, *totals)
    for doc in (README, PLAYBOOK, TOUR):
        _together(doc, _rate(report["memory"]["all_cold"]), _rate(report["memory"]["all_warm"]))
    for result in architectures.values():
        for doc in (README, PLAYBOOK):
            _together(doc, _rate(result["ex"]))
        if result["id"] != "direct":
            _together(PLAYBOOK, f"{result['savings']:.2f}%")
    methods = report["retrieval"]["holdout"]["methods"]
    before, after = methods["previous"], methods["full"]
    _together(PLAYBOOK, before["mrr"], after["mrr"])
    for doc in (README, PLAYBOOK):
        _together(doc, _rate(before["top1"]), _rate(after["top1"]), _rate(after["recall_at_3"]))


def test_a01_cash_bridge_and_l01_approved_metric(report, demo):
    run = next(item["run"] for item in demo["examples"] if item["id"] == "A01")
    scored = _full(report, "A01")
    assert [[r[k] for k in scored["columns"]] for r in run["rows"]] == scored["expected"]
    prior, current = run["rows"]
    for row in (prior, current):
        assert row["实付GMV"] - row["退款金额"] == row["净GMV"]
    for key in ("实付GMV", "退款金额", "净GMV"):
        before, after = prior[key], current[key]
        _together(README, f"{before:.2f}", f"{after:.2f}", f"{after - before:.2f}")
        _together(GUIDE, f"{before:.2f}", f"{after:.2f}")
        _together(TOUR, f"{abs(after - before):.2f}")
        if key != "退款金额":
            _together(README, f"{abs((after - before) / before):.2%}")
    channels = dict(_full(report, "L01")["actual"])
    valid = sum(channels.values())
    _together(PLAYBOOK, f"{current['实付GMV']:.2f}", f"{valid:.2f}", f"{current['净GMV']:.2f}")
    _together(PLAYBOOK, f"{valid - current['净GMV']:.2f}")
    _together(TOUR, f"{channels['自然']:.2f}", f"{valid:.2f}")


def test_a01_batch_and_reason_splits_are_separate_reconciliations(demo):
    run = next(item["run"] for item in demo["examples"] if item["id"] == "A01")
    total = run["rows"][-1]["退款金额"]
    drills = {d["title"]: d["rows"] for d in run["drills"]}
    for group in ("退款原因", "批次与商品"):
        assert sum(r["退款金额"] for r in drills[group]) == total
    delay = next(r for r in drills["退款原因"] if r["退款原因"] == "履约延迟")
    batches = {r["批次"]: r for r in drills["批次与商品"] if r["SKU"] == "AX-17"}
    for row in (delay, batches["E25Q4"]):
        percentage = f"{row['退款金额'] / total:.2%}"
        assert percentage == f"{row['退款额占比']:.2f}%"
        _together(PLAYBOOK, percentage)
        _together(TOUR, percentage)
    for batch in ("E25Q4", "N25Q4"):
        r = batches[batch]
        rates = [f"{r[k]:.2f}%" for k in ("履约延迟率", "退款率")]
        _together(PLAYBOOK, batch, r["支付订单数"], *rates)


def test_ambiguity_exercises_in_docs_match_each_branch_and_its_public_question(demo):
    library = _read(PUBLIC / "library.json")
    recordings = [*demo["examples"], *library]
    entries = {r["id"]: r for r in recordings}
    assert len(entries) == len(recordings)
    statuses = Counter(r["run"]["status"] for r in recordings)
    assert set(statuses) == {"completed", "clarify"}
    _together(README, len(entries), statuses["completed"], statuses["clarify"])
    for item in ("C01", "C02", "C03"):
        parent = entries[item]["run"]
        assert parent["status"] == "clarify" and not parent["rows"] and not parent["sql"]
        assert parent["audit"]["code"] == "scope_choice"
        for alternative, suffix in zip(parent["alternatives"], ("A", "B"), strict=True):
            variant = entries[item + suffix]
            assert alternative == {"question": variant["question"], "label": variant["title"]}
            assert variant["run"]["status"] == "completed" and variant["run"]["rows"]
    for key, doc in (("C01", PLAYBOOK), ("C02", TOUR)):
        amounts = [
            next(iter(entries[key + suffix]["run"]["rows"][0].values())) for suffix in ("A", "B")
        ]
        for page in (README, GUIDE, doc):
            _together(page, *[f"{amount:.2f}" for amount in amounts])
    delay = entries["C03A"]["run"]["rows"][0]["退款金额"]
    reasons = entries["C03B"]["run"]["rows"]
    assert delay == next(r["退款金额"] for r in reasons if r["原因"] == "履约延迟")
    _together(README, f"{delay:.2f}", f"{delay / sum(r['退款金额'] for r in reasons):.2%}")


def test_walkthrough_recomputes_segment_gaps_and_two_calendar_baselines():
    rows = {r["id"]: r["run"]["rows"] for r in _read(PUBLIC / "library.json")}
    for row in rows["X19"][-2:]:
        a, b = row["华东退款率"], row["华南退款率"]
        _together(GUIDE, f"{a:.2f}%", f"{b:.2f}%", f"{a - b:.2f}")
    pair = rows["X22"][-1]
    ads, organic = pair["广告净GMV"], pair["自然净GMV"]
    _together(GUIDE, f"{ads:.2f}", f"{organic:.2f}", f"{organic - ads:.2f}")
    [month] = rows["X20"]
    current, year, prior = month["净GMV"], month["同期净GMV"], month["上期净GMV"]
    _together(
        GUIDE,
        f"{current:.2f}",
        f"{year:.2f}",
        f"{1 - current / year:.2%}",
        f"{prior:.2f}",
        f"{1 - current / prior:.2%}",
    )
    quarter = rows["X21"][-1]
    pct = quarter["退款率"]
    _together(
        GUIDE,
        f"{pct:.2f}%",
        f"{pct - quarter['同期退款率']:.2f}",
        f"{pct - quarter['上期退款率']:.2f}",
    )


def test_copyable_sql_examples_are_runnable_through_the_normal_approval_flow(tmp_path, demo):
    """Use the exact fenced SQL a candidate might copy from each document."""
    agent = Agent(Settings(tmp_path), LLMClient(mode="local"))

    def examples(doc):
        blocks = re.findall(r"^`{3}sql\n(.*?)\n`{3}$", doc.read_text("utf8"), re.S | re.M)
        for block in blocks:
            plan = agent.ask(block, memory=False, confirm=True)
            assert plan.status == "pending" and not plan.rows, doc
            answer = agent.confirm(plan.id)
            assert answer.status == "completed" and answer.sql == plan.sql
            yield answer.rows

    [gmv] = examples(GUIDE)
    assert gmv == [{"实付GMV": 587304.10, "有效GMV": 392775.57, "净GMV": 382137.53}]
    batches, cells, buyers = examples(PLAYBOOK)
    peer = next(e for e in demo["examples"] if e["id"] == "A01")["run"]["analysis"]["peer"]
    for batch, sample in zip(batches, (peer["focus"], peer["peer"]), strict=True):
        assert batch["batch_no"] == sample["batch"]
        assert batch["n"] == sample["orders"]
        assert Decimal(str(batch["late_pct"])) == sample["delay_rate"]
        assert Decimal(str(batch["refunded_pct"])) == sample["refund_rate"]
    assert [r["delay_refunds"] for r in batches] == [375, 1]
    assert cells == [{"分组数": 56, "可对比分组": 35, "无同组对照的异常批次订单": 143}]
    _together(PLAYBOOK, *cells[0].values())
    [in_report] = examples(DOCS / "EVAL_AND_REDTEAM_REPORT.md")

    def ordered(rows):
        return {r["区域"]: r["高价值客户数"] for r in rows}

    assert ordered(buyers) == ordered(in_report) == {"华东": 47, "华南": 24, "华北": 23, "西部": 14}


@pytest.mark.parametrize("page", [README, *sorted(DOCS.glob("*.md"))], ids=lambda p: p.name)
def test_repository_links_resolve_offline(page):
    body = re.sub(r"^```.*?^```", "", page.read_text("utf8"), flags=re.S | re.M)
    for raw in re.findall(r"\]\(\s*([^\s)]+)", body):
        link = urlsplit(raw)
        if link.scheme or link.netloc:
            continue
        target = (page.parent / unquote(link.path)).resolve() if link.path else page
        assert target.is_relative_to(ROOT) and target.exists(), (page.name, raw)
        if link.fragment and target.suffix == ".md":
            text = target.read_text("utf8")
            headings = re.findall(r"^#{1,6} (.+)$", text, re.M)
            anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
            anchors.update(re.findall(r'(?:name|id)="([^"]+)"', text))
            assert unquote(link.fragment) in anchors, (page.name, raw)
