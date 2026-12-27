"""Independent ranking checks. Nothing in these tests requires a database or model."""

import hashlib
import json

import pytest

from backend.agent.intent import SUPPORTED_METRICS
from backend.eval import retrieval_probe as probe
from backend.semantic_layer import catalog
from backend.semantic_layer.search import Hit


@pytest.fixture(scope="module")
def report():
    return probe.evaluate_retrieval()


def test_manifest_was_frozen_before_the_first_measurement(report):
    body = probe.QUESTIONS.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(body).hexdigest() == report["sha256"]
    assert report["sha256"] == "91060bd8a5cae8e762bb80747f78fbff96eb59df4cc6e39910dbf2f0fcea57fc"
    rows = report["cases"]
    assert report["total"] == len(rows) == 36
    assert {row["target"] for row in rows} <= SUPPORTED_METRICS
    assert report["corpus_size"] == len(catalog.all_metrics()) > len(rows)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    for name in ("benchmark_50.json", "feedback_cases.json"):
        other = json.loads(probe.QUESTIONS.with_name(name).read_text("utf8"))
        assert not {row["question"] for row in other} & {row["question"] for row in rows}


def test_full_rank_is_the_unmodified_public_retrieval_result(report):
    size = report["corpus_size"]
    for row in report["cases"]:
        results = [m.id for m in catalog.retrieve(row["question"], k=size)]
        assert row["top3"]["full"] == results[:3]
        expected = results.index(row["target"]) + 1 if row["target"] in results else None
        assert row["rank"]["full"] == expected


def test_single_component_rankings_discard_zero_and_break_ties_by_key():
    # Combined ranking and the two independent component rankings disagree by design.
    hits = [
        Hit("third", 0.3, 0.5, 0.8),
        Hit("second", 0.2, 0, 0.8),
        Hit("first", 0.1, 0.9, 0),
    ]
    assert probe._component(hits, "bm25") == ["first", "third"]
    assert probe._component(hits, "cosine") == ["second", "third"]


def test_mrr_uses_ranks_past_three_and_counts_missing_as_zero():
    rows = [{"id": str(i), "rank": {"model": rank}} for i, rank in enumerate([1, 3, 5, None])]
    counts = probe._summary(rows, "model")
    assert counts["top1"] == {"passed": 1, "total": 4, "pct": 25.0}
    assert counts["recall_at_3"] == {"passed": 2, "total": 4, "pct": 50.0}
    assert counts["mrr"] == round((1 + 1 / 3 + 1 / 5) / 4, 4)
    assert counts["misses"] == ["2", "3"]


@pytest.mark.parametrize("method", probe.METHODS)
def test_report_counters_match_the_displayed_candidates(report, method):
    rows = report["cases"]
    counts = report["methods"][method]
    first = {row["id"] for row in rows if row["target"] in row["top3"][method][:1]}
    missing = [row["id"] for row in rows if row["target"] not in row["top3"][method]]
    assert counts["misses"] == missing
    assert counts["top1"]["passed"] == len(first)
    assert counts["recall_at_3"]["passed"] == len(rows) - len(missing)
    assert counts["top1"]["total"] == counts["recall_at_3"]["total"] == len(rows)
    for row in rows:
        rank = row["rank"][method]
        assert rank is None or 1 <= rank <= report["corpus_size"]
        assert len(row["top3"][method]) <= 3


def test_empty_candidate_lists_cannot_gain_credit_via_planner_shortcuts(monkeypatch):
    observed = []

    def no_hits(query, index, size):
        observed.append(query)
        return {key: [] for key in probe.METHODS}

    monkeypatch.setattr(probe, "_rankings", no_hits)
    report = probe.evaluate_retrieval()
    assert observed == [row["question"] for row in report["cases"]]
    for scores in report["methods"].values():
        assert scores["mrr"] == scores["top1"]["passed"] == scores["recall_at_3"]["passed"] == 0
        assert len(scores["misses"]) == report["total"]


@pytest.mark.parametrize("invalid", ["empty", "duplicate", "target", "question"])
def test_invalid_manifest_is_a_dataset_error(tmp_path, invalid):
    row = {"id": "Q1", "target": "paid_gmv", "question": "实付"}
    examples = {
        "empty": [],
        "duplicate": [row, row],
        "target": [{**row, "target": "missing_metric"}],
        "question": [{**row, "question": "  "}],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(examples[invalid]), encoding="utf8")
    with pytest.raises(ValueError):
        probe.evaluate_retrieval(path)


def test_custom_manifest_measures_only_supplied_questions_and_preserves_defaults(tmp_path, report):
    examples = json.loads(probe.QUESTIONS.read_text("utf-8"))[2:4]
    body = (json.dumps(examples, ensure_ascii=False, indent=2) + "\n").encode("utf8")
    path = tmp_path / "单独测试样本.json"
    path.write_bytes(body.replace(b"\n", b"\r\n"))
    subset = probe.evaluate_retrieval(path)
    assert subset["total"] == 2
    assert subset["cases"] == report["cases"][2:4]
    assert subset["sha256"] == hashlib.sha256(body).hexdigest()
    assert subset == probe.evaluate_retrieval(path=str(path))
    assert probe.evaluate_retrieval() == report
