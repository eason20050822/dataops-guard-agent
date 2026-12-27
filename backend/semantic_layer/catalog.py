"""Business definitions and explainable, corpus-driven hybrid retrieval."""

import json
import re
from functools import lru_cache
from pathlib import Path

from backend.models import Match, Metric
from backend.semantic_layer.facets import facet_scores, measurement_text
from backend.semantic_layer.search import Hit, HybridIndex, normalize
from backend.warehouse import TABLES

_SOURCE = Path(__file__).with_name("metrics.json")


def _compact(text: str) -> str:
    # Keep punctuation separating distinct metrics. Allow "有效的 GMV" and "净ＧＭＶ".
    cleaned = re.sub(r"[\s·]+|的", "", normalize(text))
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", cleaned).replace("≥", ">=")


def _alias_pattern(metric: Metric) -> re.Pattern[str]:
    aliases = {_compact(term) for term in [metric.title, *metric.aliases]}
    if "" in aliases:
        raise ValueError(f"Empty title or alias for {metric.id}")
    parts = []
    for alias in sorted(aliases, key=lambda a: (-len(a), a)):
        # Do not match an abbreviation such as "UV" inside another English word.
        left = "(?<![a-z])" if "a" <= alias[0] <= "z" else ""
        right = "(?![a-z])" if "a" <= alias[-1] <= "z" else ""
        if alias[-1].isdigit():
            right = r"(?!\d|\.\d)"
        parts.append(left + re.escape(alias) + right)
    return re.compile("|".join(parts))


@lru_cache(maxsize=1)
def _load() -> tuple[dict[str, Metric], HybridIndex, dict[str, re.Pattern[str]]]:
    """Validate and index the checked-in definitions once per process."""
    items: dict[str, Metric] = {}
    documents: dict[str, str] = {}
    patterns: dict[str, re.Pattern[str]] = {}
    for data in json.loads(_SOURCE.read_text(encoding="utf-8")):
        item = Metric.model_validate(data)
        if item.id in items:
            raise ValueError(f"Duplicate metric id: {item.id}")
        if not item.tables or set(item.tables).difference(TABLES):
            raise ValueError(f"Unknown source table for {item.id}")
        items[item.id] = item
        # Pitfalls often name the *wrong* metric. Keep them for the response, not ranking.
        documents[item.id] = " ".join([item.title, *item.aliases, item.definition])
        patterns[item.id] = _alias_pattern(item)
    return items, HybridIndex(documents), patterns


def all_metrics() -> list[Metric]:
    """Return independent copies in the editorial order of the catalog."""
    return [item.model_copy(deep=True) for item in _load()[0].values()]


def by_id(metric_id: str) -> Metric:
    """Unknown identifiers raise KeyError rather than silently substituting a metric."""
    return _load()[0][metric_id].model_copy(deep=True)


def _literal_lengths(query: str, patterns: dict[str, re.Pattern[str]]) -> dict[str, int]:
    """Credit a compound term only to its most specific match at that position.

    A second, separate mention of the base term is still eligible. For example,
    "有效 GMV 与 GMV" should retrieve both, while "有效 GMV" only boosts the former.
    """
    spans = [
        (match.start(), match.end(), key)
        for key, pattern in patterns.items()
        for match in pattern.finditer(query)
    ]
    lengths: dict[str, int] = {}
    furthest = -1
    for start, end, key in sorted(spans, key=lambda x: (x[0], -x[1], x[2])):
        if end > furthest:
            lengths[key] = max(end - start, lengths.get(key, 0))
            furthest = end
    return lengths


def literal_metrics(question: str) -> dict[str, int]:
    """Map each explicit, non-nested business term to its longest matched length."""
    return _literal_lengths(measurement_text(_compact(question)), _load()[2])


@lru_cache(maxsize=1)
def _glossary_names() -> frozenset[str]:
    return frozenset(
        _compact(name) for item in _load()[0].values() for name in (item.title, *item.aliases)
    )


def overlaps_metric(term: str) -> bool:
    """Reject a new term when it contains or truncates a registered phrase."""
    name = _compact(term)
    return not name or any(name in value or value in name for value in _glossary_names())


def retrieve(question: str, k: int = 4) -> list[Match]:
    """Fuse lexical, sparse-vector, phrase and business-grain evidence.

    The two-list RRF score has a maximum of 2/61. Short topic nouns receive
    less weight than specific compound phrases. Exact glossary lookups retain
    priority. Scores describe ranking signals, never calibrated probabilities.
    """
    if k <= 0 or not question.strip():
        return []
    items, index, patterns = _load()
    hits = {hit.key: hit for hit in index.search(question, k=len(items))}
    compact = _compact(question)
    lengths = _literal_lengths(measurement_text(compact), patterns)
    facets = facet_scores(compact)
    code = normalize(question)
    if code in items:
        lengths[code] = len(code)

    rankings: list[tuple[float, Hit, float, float]] = []
    for key, item in items.items():
        hit = hits.get(key, Hit(key, 0.0, 0.0, 0.0))
        # An isolated, shared Chinese character is weak evidence by itself.
        if key not in lengths and key not in facets and not hit.bm25 and hit.cosine < 0.15:
            continue
        facet = facets.get(key, 0.0)
        phrase = 0.0
        if key in lengths:
            length = lengths[key]
            if length == len(compact):
                phrase += 0.09
            elif item.category == "分析规则":
                phrase += 0.020
            elif facets.get(key) == 0:
                phrase += 0.005
            else:
                phrase += 0.009 if length <= 2 else 0.016 if length == 3 else 0.033
            phrase += min(12, length) * 0.001
        if key == code:
            phrase += 0.1
        rankings.append(
            (round(hit.score + facet + phrase, 7), hit, round(phrase, 7), round(facet, 7))
        )

    rankings.sort(key=lambda pair: (-pair[0], -pair[1].cosine, pair[1].key))
    return [
        Match(
            **items[hit.key].model_dump(),
            score=score,
            bm25=hit.bm25,
            cosine=hit.cosine,
            rrf=hit.score,
            phrase_bonus=phrase,
            facet_bonus=facet,
        )
        for score, hit, phrase, facet in rankings[:k]
    ]
