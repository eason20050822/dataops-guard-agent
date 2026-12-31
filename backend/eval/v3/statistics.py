"""Paired, within-split inference. No unpaired resampling of arms or retry events."""

import math
import random
from itertools import combinations
from statistics import fmean

from backend.eval.v3.study import ARMS, SPLITS

SEED = 20261231
DRAWS = 20_000


def percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    k = (len(sorted_values) - 1) * q
    lo = math.floor(k)
    return sorted_values[lo] + (k - lo) * (sorted_values[math.ceil(k)] - sorted_values[lo])


def _interval(values: list[float]) -> list[float] | None:
    if not values:
        return None
    values.sort()
    return [round(percentile(values, q), 3) for q in (0.025, 0.975)]


def resamples(n: int, seed: int, draws: int) -> list[list[int]]:
    rng = random.Random(seed)
    return [[rng.randrange(n) for _ in range(n)] for _ in range(draws)]


def _mean_interval(values: list[float], samples: list[list[int]]) -> list[float]:
    return _interval([sum(values[i] for i in row) / len(row) for row in samples])


def _timing(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "n": len(values),
        "total": round(sum(values), 3),
        "mean": round(fmean(values), 3) if values else None,
        "p50": round(percentile(ordered, 0.5), 3) if values else None,
        "p95": round(percentile(ordered, 0.95), 3) if values else None,
    }


def exact_mcnemar(wins: int, losses: int) -> float:
    k = wins + losses
    tail = sum(math.comb(k, z) for z in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**k)


def paired(rows: list[dict], left: str, right: str, samples: list[list[int]]) -> dict:
    """The unit is a question. Positive differences favor the second arm."""
    delta = [int(r["arms"][right]["correct"]) - int(r["arms"][left]["correct"]) for r in rows]
    wins = [row["id"] for d, row in zip(delta, rows, strict=True) if d == 1]
    losses = [row["id"] for d, row in zip(delta, rows, strict=True) if d == -1]
    costs = [r["arms"][right]["wall_ms"] - r["arms"][left]["wall_ms"] for r in rows]
    return {
        "left": left,
        "right": right,
        "n": len(delta),
        "wins": wins,
        "losses": losses,
        "ties": delta.count(0),
        "delta_pp": round(fmean(delta) * 100, 3),
        "ci95_pp": _mean_interval([100 * d for d in delta], samples),
        "mcnemar_p": exact_mcnemar(len(wins), len(losses)),
        "wall_delta_ms": round(fmean(costs), 3),
        "wall_ci95_ms": _mean_interval(costs, samples),
    }


def holm(pairs: list[dict]) -> None:
    """Adjust across all six preregistered comparisons without pooling EX."""
    largest = 0.0
    for index, pair in enumerate(sorted(pairs, key=lambda x: x["mcnemar_p"])):
        p = (len(pairs) - index) * pair["mcnemar_p"]
        largest = min(1.0, max(largest, p))
        pair["holm_p"] = largest


def aggregate(runs: list[dict], samples: list[list[int]]) -> dict:
    retries = [r for r in runs if r["retried"]]
    broken = [r for r in retries if r["first"] == "invalid"]
    counts = [r["correct"] for r in runs]
    assessments = [e for r in runs for e in r["evaluations"]]
    attempts = [a for r in runs for a in r["attempts"]]
    probes = [p for a in attempts for p in a["probes"]]
    calls = [c for r in runs for c in r["calls"]]
    exposure = [sum(a["probe_ms"] for a in r["attempts"]) for r in runs]
    waits = [sum(a["wait_ms"] for a in r["attempts"]) for r in runs]
    recovery = []
    for row in samples:
        denominator = sum(runs[i]["retried"] for i in row)
        if denominator:
            recovery.append(100 * sum(runs[i]["rescued"] for i in row) / denominator)
    return {
        "n": len(runs),
        "correct": sum(counts),
        "ex_ci95_pct": _mean_interval([100 * x for x in counts], samples),
        "completed": sum(r["status"] == "completed" for r in runs),
        "wrong_returned": sum(r["status"] == "completed" and not r["correct"] for r in runs),
        "first_correct": sum(r["first"] == "correct" for r in runs),
        "retried": len(retries),
        "eligible": sum(r["first"] != "correct" for r in retries),
        "after_retry_completed": sum(r["status"] == "completed" for r in retries),
        "after_retry_correct": sum(r["correct"] for r in retries),
        "rescued": sum(r["rescued"] for r in retries),
        "rescue_ci95_pct": _interval(recovery),
        "rescue_bootstrap_n": len(recovery),
        "lost_correct": sum(r["lost_correct"] for r in runs),
        "broken_retried": len(broken),
        "fixed_execution": sum(r["status"] == "completed" for r in broken),
        "fixed_answer": sum(r["correct"] for r in broken),
        "semantic_rejections": sum(e["semantic_rejection"] for e in assessments),
        "silent_events": sum(e["silent_block"] for e in assessments),
        "silent_cases": sum(any(e["silent_block"] for e in r["evaluations"]) for r in runs),
        "blocked_correct": sum(e["correct_block"] for e in assessments),
        "lost_obligation_events": sum(e["lost_obligation"] for e in assessments),
        "fanout_checks": sum(p["kind"] == "fanout" for p in probes),
        "multiplied": sum(p["state"] == "multiplied" for p in probes),
        "probe_count": len(probes),
        "probe_ms": _timing([p["elapsed_ms"] for p in probes]),
        "probe_per_case_ms": _timing(exposure),
        "probe_per_case_ci95_ms": _mean_interval(exposure, samples) if probes else None,
        "wait_per_case_ms": _timing(waits),
        "wait_per_case_ci95_ms": _mean_interval(waits, samples) if probes else None,
        "calls": len(calls),
        "prompt_tokens": sum(c["response"]["usage"]["prompt_tokens"] for c in calls),
        "completion_tokens": sum(c["response"]["usage"]["completion_tokens"] for c in calls),
        "request_ms": _timing([c["latency_ms"] for c in calls]),
        "wall_ms": _timing([r["wall_ms"] for r in runs]),
    }


def summary(cases: list[dict]) -> dict:
    result = {"seed": SEED, "draws": DRAWS, "splits": {}}
    comparisons = []
    for index, split in enumerate(SPLITS):
        rows = [q for q in cases if q["split"] == split]
        if len(rows) != 15 or len({q["id"] for q in rows}) != 15:
            raise ValueError("Each split must contain 15 distinct paired cases")
        samples = resamples(len(rows), SEED + index, DRAWS)
        pairs = [paired(rows, x, y, samples) for x, y in combinations(ARMS, 2)]
        comparisons.extend(pairs)
        result["splits"][split] = {
            "first_identical": sum(
                len(
                    {
                        r["calls"][0]["response"]["choices"][0]["message"]["content"]
                        for r in case["arms"].values()
                    }
                )
                == 1
                for case in rows
            ),
            "arms": {a: aggregate([r["arms"][a] for r in rows], samples) for a in ARMS},
            "pairs": pairs,
        }
    holm(comparisons)
    return result
