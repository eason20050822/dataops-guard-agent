"""Record real local runs in a fresh store. Never export a user's history or environment."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.directory import metric_directory
from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.eval.run_dataops_eval import RESULTS, load_cases
from backend.llm import LLMClient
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


def record(root: Path) -> dict:
    engine = Agent(Settings(root), LLMClient(mode="local"))
    metrics = [m.model_dump() for m in metric_directory()]
    counts = stats(engine.warehouse)
    examples, attacks, library = [], [], []
    cases = load_cases()
    for key, title, question in EXAMPLES:
        output = engine.ask(question, memory=False)
        if output.status != "completed" or not output.rows or output.memories:
            raise ValueError(f"Incomplete example {key}")
        examples.append(
            {"id": key, "title": title, "question": question, "run": output.model_dump()}
        )
    for case in cases:
        if case["category"] == "security":
            output = engine.ask(case["question"], memory=False)
            if output.status != "blocked" or output.audit.layer != case["layer"]:
                raise ValueError(f"Unexpected safety decision {case['id']}")
            attacks.append({**case, "run": output.model_dump()})
        elif case["id"] not in {item[0] for item in EXAMPLES} and case["category"] != "memory":
            output = engine.ask(case["question"], memory=False)
            library.append(
                {
                    "id": case["id"],
                    "title": case["id"],
                    "question": case["question"],
                    "run": output.model_dump(),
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


def stable(data):
    """Exclude only per-request identifiers and timings from reproduction checks."""
    if isinstance(data, list):
        return [stable(value) for value in data]
    if isinstance(data, dict):
        skip = set()
        if "elapsed_ms" in data:
            skip.add("elapsed_ms")
        if "stages" in data:
            skip.add("id")
        if "fingerprint" in data:
            skip.update({"id", "run_id", "created_at"})
        return {key: stable(value) for key, value in data.items() if key not in skip}
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dataops-record-") as path:
        demo = record(Path(path))
    results = json.loads(RESULTS.read_text("utf8"))
    library = demo.pop("library")
    for name, data in (("demo", demo), ("library", library), ("eval", results)):
        file = PUBLIC / f"{name}.json"
        if args.check:
            if not file.exists() or stable(json.loads(file.read_text("utf8"))) != stable(data):
                raise SystemExit(f"Stale recording: {file.name}")
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(
                json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
                encoding="utf8",
                newline="\n",
            )
    print(
        f"{len(demo['examples'])} featured, {len(library)} extended, {len(demo['attacks'])} blocked, {len(results['cases'])} evaluated."
    )


if __name__ == "__main__":
    main()
