"""Compare ranking stages before any planner rules or feedback can influence retrieval.

Each question has one target. Rank 1 is best. A missing target has reciprocal
rank zero. Recall@3 and top-1 use every question, including empty result sets.
"""

import hashlib
import json
from pathlib import Path

from backend.eval.scoring import rate
from backend.semantic_layer import catalog
from backend.semantic_layer.search import Hit, HybridIndex

QUESTIONS = Path(__file__).with_name("retrieval_questions.json")
METHODS = ("bm25", "cosine", "rrf", "full")


def _component(hits: list[Hit], field: str) -> list[str]:
    """Sort positive public component scores, breaking ties by document ID."""
    positive = [hit for hit in hits if getattr(hit, field) > 0]
    return [hit.key for hit in sorted(positive, key=lambda h: (-getattr(h, field), h.key))]


def _rankings(query: str, index: HybridIndex, size: int) -> dict[str, list[str]]:
    # Only the query goes to the catalog, never the label, planner or learned feedback.
    hits = index.search(query, k=size)
    return {
        "bm25": _component(hits, "bm25"),
        "cosine": _component(hits, "cosine"),
        "rrf": [hit.key for hit in hits],
        "full": [hit.id for hit in catalog.retrieve(query, k=size)],
    }


def _summary(cases: list[dict], method: str) -> dict:
    ranks = {row["id"]: row["rank"][method] for row in cases}
    misses = [key for key, rank in ranks.items() if rank is None or rank > 3]
    total = len(cases)
    return {
        "top1": rate(sum(rank == 1 for rank in ranks.values()), total),
        "recall_at_3": rate(total - len(misses), total),
        "mrr": round(sum(1 / rank for rank in ranks.values() if rank) / total, 4),
        "misses": misses,
    }


def evaluate_retrieval(path: str | Path | None = None) -> dict:
    """Run the independent single-label catalog benchmark on all published documents."""
    manifest = Path(path) if path is not None else QUESTIONS
    body = manifest.read_bytes().replace(b"\r\n", b"\n")
    questions = json.loads(body)
    # Read the exact same cached corpus as retrieve(). Rebuilding a simplified
    # title-only corpus here would give the four methods different input evidence.
    documents, index, _ = catalog._load()
    if not questions or any(
        len({row[key] for row in questions}) != len(questions)
        for key in ("id", "target", "question")
    ):
        raise ValueError("Expected a nonempty set of unique IDs, targets and questions")
    if any(q["target"] not in documents or not q["question"].strip() for q in questions):
        raise ValueError("Unknown target metric or empty question")
    cases = []
    for row in questions:
        lists = _rankings(row["question"], index, len(documents))
        target = row["target"]
        cases.append(
            {
                **row,
                "rank": {
                    method: keys.index(target) + 1 if target in keys else None
                    for method, keys in lists.items()
                },
                "top3": {method: keys[:3] for method, keys in lists.items()},
            }
        )
    return {
        "total": len(cases),
        "corpus_size": len(documents),
        "sha256": hashlib.sha256(body).hexdigest(),
        "methods": {method: _summary(cases, method) for method in METHODS},
        "cases": cases,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate_retrieval(), ensure_ascii=False, indent=2))
