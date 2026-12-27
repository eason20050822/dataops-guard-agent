"""Run the local benchmark in fresh, isolated stores. No external APIs or live user state."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.eval.experiments import NAMES, ablate, repair_probes, score_run, summarize
from backend.eval.memory_trial import replay_core, teach_and_measure, verify_controls
from backend.eval.retrieval_comparison import run_comparison
from backend.eval.scoring import rate, reference
from backend.llm import LLMClient
from backend.semantic_layer.catalog import all_metrics
from backend.warehouse import build_warehouse, stats

FOLDER = Path(__file__).resolve().parent
REPORT = ROOT / "docs" / "EVAL_AND_REDTEAM_REPORT.md"
RESULTS = FOLDER / "results.json"


def _v1() -> dict:
    return json.loads((FOLDER / "v1_snapshot.json").read_text("utf-8"))


def load_cases() -> list[dict]:
    core = (FOLDER / "benchmark_40.json").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(core).hexdigest() != _v1()["core_sha256"]:
        raise ValueError("Benchmark v1 changed. Keep the historical comparison immutable.")
    cases = json.loads((FOLDER / "benchmark_50.json").read_text("utf-8"))
    if cases[:40] != json.loads(core):
        raise ValueError("The first 40 questions and references must be identical to eval-v1")
    distribution = Counter(case["category"] for case in cases)
    if distribution != {"basic": 12, "semantic": 12, "attribution": 6, "security": 15, "memory": 5}:
        raise ValueError("Invalid 50-case benchmark split")
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Duplicate benchmark id")
    return cases


def _history(version: str, architectures: list[dict]) -> dict:
    full = next(a for a in architectures if a["id"] == "full")
    return {"version": version, "total": 40, **full, "architectures": architectures}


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
    memory_cases = [c for c in cases if c["category"] == "memory"]
    for index, case in enumerate(cases):
        if index == 40:
            # The original comparison has already run with no feedback.
            (main, holdout), trial = teach_and_measure((main, holdout), memory_cases)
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
                if "preview" in second:
                    outcome["secondary_preview"] = second["preview"]
            outcomes[variant] = outcome
        item["outcomes"] = outcomes
        details.append(item)
    repairs = repair_probes(main.warehouse, holdout.warehouse)
    trial["core_replay"] = replay_core((main, holdout), cases[:40], details[:40])
    trial.update(verify_controls(main, memory_cases, trial))
    current_core = [summarize(details[:40], key, repairs) for key in NAMES]
    current = [summarize(details, key, repairs) for key in NAMES]
    core_ex = current_core[-1]["ex"]
    trial["all_cold"] = rate(
        core_ex["passed"] + trial["cold"]["passed"], core_ex["total"] + len(memory_cases)
    )
    repeated = trial["core_replay"]["ex"]
    trial["all_warm"] = rate(
        repeated["passed"] + trial["warm"]["passed"], repeated["total"] + len(memory_cases)
    )
    old = _v1()
    return {
        "version": "v2",
        "history": [_history("v1", old["architectures"]), _history("v2", current_core)],
        "memory": trial,
        "retrieval": run_comparison(),
        "baseline": {
            "tag": old["tag"],
            "commit": old["commit"],
            "core_sha256": old["core_sha256"],
            "review": old["review"],
        },
        "warehouse": {
            "seed": 42,
            "secondary_seed": 73,
            "rows": sum(counts.values()),
            "tables": counts,
            "metric_count": len(all_metrics()),
        },
        "architectures": current,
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
    trial = result["memory"]
    print(
        "Memory",
        " -> ".join(str(row["accuracy"]) + "%" for row in trial["curve"]),
        f"controls={trial['controls']['passed']}/{trial['controls']['total']}",
    )
    for dataset in ("development", "holdout"):
        methods = result["retrieval"][dataset]["methods"]
        current = methods["full"]
        print(
            f"Retrieval {dataset}",
            f"Top1={methods['previous']['top1']['passed']}->{current['top1']['passed']}/{current['top1']['total']}",
            f"R@3={current['recall_at_3']['pct']}%",
            f"MRR={current['mrr']:.4f}",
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
