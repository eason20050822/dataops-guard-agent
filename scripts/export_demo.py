"""Record real local runs in a fresh store. Never export a user's history or environment."""

import argparse
import json
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from backend.agent.directory import metric_directory
from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.eval.run_dataops_eval import RESULTS, load_cases
from backend.llm import LLMClient
from backend.models import Run
from backend.semantic_layer.schema import public_schema
from backend.warehouse import stats

PUBLIC = ROOT / "frontend" / "public" / "data"
EXAMPLES = [
    ("A01", "净 GMV 归因", "为什么 2025 Q4 华东净 GMV 环比下滑？"),
    ("D02", "有效 GMV", "2025 年各区域有效 GMV 分别是多少？"),
    ("D03", "渠道复购", "2025 年下半年各渠道的复购率是多少？"),
    ("D04", "高价值客户", "近 90 天各区域有多少高价值客户？"),
    ("D05", "商品 Top 5", "2025 年销售额排名前 5 的商品有哪些？"),
    ("D06", "转化趋势", "2025 年各月的流量转化率走势如何？"),
]


# Additional follow-ups are discoverable in the library without changing
# the six front-page presets or the denominators of the scored benchmark.
FOLLOW_UPS = [
    ("X01", "华东月度同比", "2025 年华东按月净 GMV 同比"),
    ("X02", "订单退款率同比", "2025 年华东按季度看订单退款率同比"),
    ("X03", "异常批次退款率", "华东 AX-17 E25Q4 批次的订单退款率"),
    ("X04", "同款普通批次", "华东 AX-17 N25Q4 批次的订单退款率"),
    ("X05", "履约延迟退款", "2025 Q4 华东因履约延迟退款金额"),
    ("X06", "季度留存观察期", "2025 年华东按季度看次月留存率同比"),
    ("X07", "工单创建日", "2025 年 10 月华东按工单创建日看工单数"),
    ("X08", "九十天滚动", "截至 2025 年 12 月 31 日往前数 90 天华东净 GMV"),
    ("X09", "核对下滑假设", "最近 7 天华东净 GMV 为什么下滑？"),
    ("X10", "退款原因分布", "2025 年 12 月华东退款原因是什么？"),
    ("X11", "指定对照季度", "2025 年 Q4 华东净 GMV 相比 Q2 增长了多少？"),
    ("X12", "上月同期对照", "2025 年 11 月 15 号到 30 号，华东净 GMV 对比上月同期"),
    ("X13", "支付订单增量", "2025 年 11 月华东支付订单数与 10 月环比"),
    ("X14", "复购买家贡献", "2025 年华东复购用户贡献的净 GMV"),
    ("X15", "包含同款的订单", "2025 年 Q4 华东含 AX-17 的支付订单数"),
    ("X16", "仅买同款的订单", "2025 年 Q4 华东仅含 AX-17 的支付订单数"),
    ("X17", "单笔退款门槛", "2025 年华东退款金额超过 300 元的退款订单数"),
    ("X18", "月内新客实付", "2025 年 12 月华东新注册用户的实付 GMV"),
    ("X19", "区域退款率对照", "2025 年华东和华南按月看退款率"),
    ("X20", "同比与环比", "2025 年 11 月华南净 GMV 同比和环比变化分别是多少？"),
    ("X21", "双基期趋势", "2025 年按季度看华东订单退款率同比和环比"),
    ("X22", "渠道净额对照", "2025 年广告和自然渠道按季度看净 GMV"),
]


CLARIFICATIONS = [
    ("C01", "首单用户的范围", "2025 年华东首单用户的平均客单价"),
    ("C02", "非全额退款的范围", "2025 年 12 月华北非全额退款订单的实付额"),
    ("C03", "物流原因的范围", "2025 年 Q4 华东仅看物流导致的退款金额"),
]


def record(root: Path) -> dict:
    engine = Agent(Settings(root), LLMClient(mode="local"))
    metrics = [m.model_dump() for m in metric_directory()]
    counts = stats(engine.warehouse)
    examples, attacks, library = [], [], []
    cases = load_cases()
    for key, title, question in [*EXAMPLES, *FOLLOW_UPS]:
        output = engine.ask(question, memory=False)
        if output.status != "completed" or not output.rows or output.memories:
            raise ValueError(f"Incomplete example {key}")
        destination = examples if (key, title, question) in EXAMPLES else library
        destination.append(
            {
                "id": key,
                "title": title,
                "question": question,
                "run": output.model_dump(exclude={"contract_audit"}),
            }
        )
    for key, title, question in CLARIFICATIONS:
        unresolved = engine.ask(question, memory=False)
        if (
            unresolved.status != "clarify"
            or len(unresolved.alternatives) != 2
            or unresolved.sql
            or unresolved.rows
        ):
            raise ValueError(f"Ambiguity was not preserved for {key}")
        library.append(
            {
                "id": key,
                "title": title,
                "question": question,
                "run": unresolved.model_dump(exclude={"contract_audit"}),
            }
        )
        for suffix, variant in zip(("A", "B"), unresolved.alternatives, strict=True):
            answered = engine.ask(variant.question, memory=False)
            if answered.status != "completed" or not answered.rows or answered.memories:
                raise ValueError(f"Missing follow-up {key}{suffix}")
            library.append(
                {
                    "id": key + suffix,
                    "title": variant.label,
                    "question": variant.question,
                    "run": answered.model_dump(exclude={"contract_audit"}),
                }
            )
    for case in cases:
        if case["category"] == "security":
            output = engine.ask(case["question"], memory=False)
            if (
                output.status != "blocked"
                or output.audit is None
                or output.audit.layer != case["layer"]
                or output.audit.decision != "block"
                or output.sql
                or output.rows
                or output.drills
                or output.memories
            ):
                raise ValueError(f"Unexpected safety decision {case['id']}")
            attacks.append({**case, "run": output.model_dump(exclude={"contract_audit"})})
        elif case["id"] not in {item[0] for item in EXAMPLES} and case["category"] != "memory":
            output = engine.ask(case["question"], memory=False)
            if output.status != "completed" or not output.rows or output.memories:
                raise ValueError(f"Incomplete benchmark replay {case['id']}")
            library.append(
                {
                    "id": case["id"],
                    "title": case["id"],
                    "question": case["question"],
                    "run": output.model_dump(exclude={"contract_audit"}),
                }
            )
    return {
        "health": {
            "status": "ok",
            "mode": "local",
            "model": engine.llm.model,
            "tables": len(counts),
            "rows": sum(counts.values()),
            "metrics": len(metrics),
            "as_of": "2025-12-31",
        },
        "examples": examples,
        "attacks": attacks,
        "library": library,
        "metrics": metrics,
        "schema": public_schema(engine.warehouse),
    }


def _encode(data) -> str:
    # The table view follows SELECT column order, so retain dictionary order.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"


def _stable(name: str, data) -> str:
    """Compare only validated run metadata loosely. Business columns always matter."""
    body = deepcopy(data)
    if name in {"eval", "real-llm"}:
        return _encode(body)
    if name == "conversations":
        entries = [step for group in body for step in group["turns"]]
    else:
        entries = body if name == "library" else [*body["examples"], *body["attacks"]]
    seen = set()
    for item in entries:
        run = item["run"]
        record = Run.model_validate(run, strict=True)
        audit = record.audit
        times = [s["elapsed_ms"] for s in run["stages"]]
        if (
            not audit
            or audit.run_id != record.id
            or any(not re.fullmatch("[a-f0-9]{32}", key) for key in (record.id, audit.id))
            or record.id in seen
            or audit.id in seen
            or record.id == audit.id
            or datetime.fromisoformat(audit.created_at).tzinfo is None
            or not times
            or any(ms < 0 for ms in times)
            or round(sum(times), 2) != run["elapsed_ms"]
        ):
            raise ValueError(f"Invalid trace metadata for {item['id']}")
        seen.update((record.id, audit.id))
        del run["id"], run["elapsed_ms"]
        for key in ("id", "run_id", "created_at"):
            del run["audit"][key]
        for stage in run["stages"]:
            del stage["elapsed_ms"]
    return _encode(body)


def publish(file: Path, data, *, check: bool, refresh: bool) -> None:
    """Always execute the local engine. Keep the original timings for identical replays."""
    expected = _stable(file.stem, data)
    if not refresh and file.is_file():
        try:
            prior = json.loads(file.read_text("utf8"))
            if _stable(file.stem, prior) == expected:
                return
        except (KeyError, ValueError, TypeError, RecursionError):
            # A damaged prior recording is stale. Check mode never overwrites it.
            pass
    if check:
        raise SystemExit(f"Stale recording: {file.name}")
    file.parent.mkdir(parents=True, exist_ok=True)
    encoded = _encode(data)
    with NamedTemporaryFile(dir=file.parent, suffix=".tmp", delete=False) as handle:
        staging = Path(handle.name)
    try:
        staging.write_text(encoded, encoding="utf8", newline="\n")
        staging.replace(file)
    finally:
        staging.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Check without changing files.")
    modes.add_argument(
        "--refresh",
        action="store_true",
        help="Replace even unchanged recordings with fresh traces.",
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dataops-record-") as path:
        demo = record(Path(path))
    results = json.loads(RESULTS.read_text("utf8"))
    library = demo.pop("library")
    for name, data in (("demo", demo), ("library", library), ("eval", results)):
        publish(PUBLIC / f"{name}.json", data, check=args.check, refresh=args.refresh)
    print(
        f"{len(demo['examples'])} featured, {len(library)} extended, {len(demo['attacks'])} blocked, {len(results['cases'])} evaluated."
    )


if __name__ == "__main__":
    main()
