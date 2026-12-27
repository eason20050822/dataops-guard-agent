"""Pair two frozen, single-label manifests with the same pre-change ranker.

Historical predictions are files. All current predictions are recomputed by the
public retriever. Neither list is available to the warehouse or intent parser.
"""

import hashlib
import json
from pathlib import Path

from backend.eval.retrieval_probe import QUESTIONS, _summary, evaluate_retrieval
from backend.semantic_layer.catalog import all_metrics

BASELINE = "7537719f19d03e3eef3f3de9a7d71020f41ceb24"
RERANKER = "51f83e9e5619dd53a07fdf5c383cee4175bcdb2b"
HOLDOUT = QUESTIONS.with_name("retrieval_holdout.json")
_SNAPSHOTS = {
    "retrieval_initial.json": "f99f43f56545f856329a066b83c64dddfcb89bf7268fbb1682f034c4e85bf46b",
    "retrieval_holdout_initial.json": "a0af69089abd283208af31cd115077b58e5c5aef5ea2092c066a81d83b67c83b",
}


def _previous(path: Path) -> dict:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != _SNAPSHOTS[path.name]:
        raise ValueError(f"Changed historical predictions in {path.name}")
    return json.loads(raw)


def _pair(current: dict, previous: dict) -> dict:
    if any(current[key] != previous[key] for key in ("total", "corpus_size", "sha256")):
        raise ValueError("Two ranking methods were evaluated on different data")
    transitions = {"gained": [], "lost": []}
    for new, old in zip(current["cases"], previous["cases"], strict=True):
        if any(new[k] != old[k] for k in ("id", "question", "target")):
            raise ValueError("A historical item has an incompatible label or question")
        for field in ("rank", "top3"):
            new[field]["previous"] = old[field]["full"]
        before, after = new["rank"]["previous"], new["rank"]["full"]
        if (before == 1) != (after == 1):
            transitions["gained" if after == 1 else "lost"].append(new["id"])
    historical = _summary(current["cases"], "previous")
    if historical != previous["methods"]["full"]:
        raise ValueError("Historical totals do not match the preserved item-level ranks")
    current["methods"]["previous"] = historical
    current["transitions"] = transitions
    return current


def run_comparison() -> dict:
    development = _pair(
        evaluate_retrieval(QUESTIONS), _previous(QUESTIONS.with_name("retrieval_initial.json"))
    )
    holdout = _pair(
        evaluate_retrieval(HOLDOUT),
        _previous(HOLDOUT.with_name("retrieval_holdout_initial.json")),
    )
    if {c["question"] for c in development["cases"]} & {c["question"] for c in holdout["cases"]}:
        raise ValueError("A development question was reused in the sealed holdout")
    return {
        "baseline_commit": BASELINE,
        "reranker_commit": RERANKER,
        "titles": {metric.id: metric.title for metric in all_metrics()},
        "development": development,
        "holdout": holdout,
    }
