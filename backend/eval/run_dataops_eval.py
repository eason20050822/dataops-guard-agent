"""Run the local benchmark in fresh, isolated stores. No external APIs or live user state."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.eval.experiments import NAMES, ablate, repair_probes, score_run, summarize
from backend.eval.scoring import reference
from backend.llm import LLMClient
from backend.semantic_layer.catalog import all_metrics
from backend.warehouse import build_warehouse, stats

FOLDER = Path(__file__).resolve().parent
REPORT = ROOT / "docs" / "EVAL_AND_REDTEAM_REPORT.md"
RESULTS = FOLDER / "results.json"


def load_cases() -> list[dict]:
    cases = json.loads((FOLDER / "benchmark_40.json").read_text("utf-8"))
    distribution = Counter(case["category"] for case in cases)
    if distribution != {"basic": 12, "semantic": 12, "attribution": 6, "security": 10}:
        raise ValueError("Invalid 40-case benchmark split")
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Duplicate benchmark id")
    return cases


def _agents(root: Path) -> tuple[Agent, Agent]:
    main = Agent(Settings(root / "main"), LLMClient(mode="local"))
    other = Settings(root / "holdout")
    build_warehouse(other.warehouse, seed=73)
    return main, Agent(other, LLMClient(mode="local"))


def evaluate(root: Path) -> dict:
    main, holdout = _agents(root)
    counts = stats(main.warehouse)
    cases = load_cases()
    details = []
    for case in cases:
        security = case["category"] == "security"
        paired = case["category"] in {"semantic", "memory"}
        gold = [] if security else reference(main.warehouse, case)
        second_gold = reference(holdout.warehouse, case) if paired else []
        item = {field: val for field, val in case.items() if field != "gold"}
        outcomes = {}
        for variant in NAMES:
            run = ablate(main, case, variant)
            outcome = score_run(run, case, gold)
            if paired:
                second = score_run(ablate(holdout, case, variant), case, second_gold)
                outcome["consistent"] = bool(outcome["passed"] and second["passed"])
                outcome["secondary"] = second["passed"]
            outcomes[variant] = outcome
        item["outcomes"] = outcomes
        details.append(item)
    repairs = repair_probes(main.warehouse)
    return {
        "version": "v1",
        "warehouse": {
            "seed": 42,
            "secondary_seed": 73,
            "rows": sum(counts.values()),
            "tables": counts,
            "metric_count": len(all_metrics()),
        },
        "architectures": [summarize(details, key, repairs) for key in NAMES],
        "cases": details,
        "repairs": repairs,
    }


def _save(path: Path, body: str, check: bool):
    if check:
        if not path.exists() or path.read_text("utf-8") != body:
            raise SystemExit(f"Stale artifact: {path.relative_to(ROOT)}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Verify the committed metrics without rewriting them."
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dataops-eval-") as tmp:
        result = evaluate(Path(tmp))
    print(
        f"DataOps {result['version']} | {len(result['cases'])} cases | {result['warehouse']['rows']:,} warehouse rows"
    )
    for arch in result["architectures"]:
        print(
            arch["name"],
            *(
                f"{key}={arch[key]['passed']}/{arch[key]['total']}"
                for key in ("ex", "semantic", "attribution", "repair", "security")
            ),
            f"context={arch['savings']}%",
        )
    for case in result["cases"]:
        outcome = case["outcomes"]["full"]
        if not outcome["passed"]:
            print("REVIEW", case["id"], outcome["detail"])
    _save(
        RESULTS,
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        args.check,
    )
    from backend.eval.report import render

    _save(REPORT, render(result), args.check)


if __name__ == "__main__":
    main()
