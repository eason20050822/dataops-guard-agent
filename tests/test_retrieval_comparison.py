"""Historical integrity and a true first measurement on a separately authored set."""

import hashlib
import json
from copy import deepcopy

import pytest

from backend.agent.intent import SUPPORTED_METRICS
from backend.eval import retrieval_comparison as history
from backend.eval.retrieval_probe import METHODS, evaluate_retrieval


@pytest.fixture(scope="module")
def experiment():
    return history.run_comparison()


def test_sealed_manifest_does_not_reuse_the_planner_or_development_questions(experiment):
    holdout = experiment["holdout"]
    assert holdout["sha256"] == "c38c3af598c32f7591e24ec5c4354910e9aa767ec8d37b82d46260ff40d5ad97"
    assert {c["target"] for c in holdout["cases"]} == SUPPORTED_METRICS
    sources = [experiment["development"]["cases"]]
    for name in ("benchmark_50.json", "feedback_cases.json"):
        sources.append(json.loads(history.HOLDOUT.with_name(name).read_text("utf8")))
    seen = {c["question"] for rows in sources for c in rows}
    assert seen.isdisjoint(c["question"] for c in holdout["cases"])


def test_first_measurement_is_reproducible_without_a_copy_of_the_answers():
    computed = evaluate_retrieval(history.HOLDOUT)
    canonical = json.dumps(computed, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    # Freeze all ranks and top-three lists, not only the headline number.
    assert hashlib.sha256(canonical.encode()).hexdigest() == (
        "6361884f16123cf3eaf1f2e2de278cef0eabe7357c9d1a1b70045803dade58c4"
    )


@pytest.mark.parametrize("split", ["development", "holdout"])
def test_all_displayed_movement_comes_from_paired_predictions(experiment, split):
    probe = experiment[split]
    counts = probe["methods"]
    transitions = {"gained": [], "lost": []}
    for case in probe["cases"]:
        for key in (*METHODS, "previous"):
            rank, first_three = case["rank"][key], case["top3"][key]
            assert set(first_three) <= experiment["titles"].keys()
            assert (case["target"] in first_three) == (rank is not None and rank <= 3)
            if rank and rank <= 3:
                assert first_three[rank - 1] == case["target"]
        before = case["target"] in case["top3"]["previous"][:1]
        after = case["target"] in case["top3"]["full"][:1]
        if before and not after:
            transitions["lost"].append(case["id"])
        if after and not before:
            transitions["gained"].append(case["id"])
    assert transitions == probe["transitions"]
    change = len(transitions["gained"]) - len(transitions["lost"])
    assert counts["full"]["top1"]["passed"] - counts["previous"]["top1"]["passed"] == change


@pytest.mark.parametrize("field", ["sha256", "question", "target", "score"])
def test_incompatible_comparisons_fail_even_if_lengths_agree(field):
    old = history._previous(history.HOLDOUT.with_name("retrieval_holdout_initial.json"))
    same = deepcopy(old)
    if field == "sha256":
        old[field] = "0" * 64
    elif field == "score":
        old["methods"]["full"]["mrr"] = 0
    else:
        old["cases"][1][field] = old["cases"][0][field]
    with pytest.raises(ValueError):
        history._pair(same, old)


def test_modified_historical_predictions_are_never_used(tmp_path):
    tampered = tmp_path / "retrieval_initial.json"
    tampered.write_text('{"different":true}', encoding="utf-8")
    with pytest.raises(ValueError, match="historical predictions"):
        history._previous(tampered)
