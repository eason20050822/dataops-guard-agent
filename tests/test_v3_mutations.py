"""Post-freeze diagnostic. A matching result need not imply a matching contract.

Only the published deterministic console is used. Never submit these modified
queries to a production database or count them as real-model generations.
"""

import json
from collections import Counter

from sqlglot import exp, parse_one

from backend.contracts.models import SemanticContract
from backend.contracts.verifier import verify_sql
from backend.eval.scoring import same_rows
from backend.eval.v3.integrity import PROJECT
from backend.guardrails import execute_readonly, guard_sql
from backend.warehouse import build_warehouse


def _plans():
    path = PROJECT / "frontend/public/data/contracts.json"
    plans = {}
    for audit in json.loads(path.read_bytes())["byRun"].values():
        step = audit["attempts"][-1]
        assert step["status"] == "accepted"
        contract = SemanticContract.model_validate(audit["contract"])
        # The same SQL can also be reached with inherited dialogue slots.
        spec = contract.model_copy(update={"inherited": ()})
        assert plans.setdefault(step["sql"], spec) == spec
    return plans


def _remove_one_filter(sql):
    """Delete exactly one complete conjunct, preserving nested SELECT scopes."""
    tree = parse_one(sql, read="sqlite")
    for level, where in enumerate(tree.find_all(exp.Where)):
        predicate = where.this
        terms = list(predicate.flatten()) if isinstance(predicate, exp.And) else [predicate]
        for index, omitted in enumerate(terms):
            changed = tree.copy()
            target = list(changed.find_all(exp.Where))[level]
            rest = terms[:index] + terms[index + 1 :]
            if rest:
                target.set("this", exp.and_(*rest))
            else:
                target.parent.set("where", None)
            yield omitted.sql(dialect="sqlite"), changed.sql(dialect="sqlite")


def _values(path, query):
    return [list(row.values()) for row in execute_readonly(path, guard_sql(query))]


def test_single_predicate_deletions_can_evade_result_comparison(tmp_path):
    plans = _plans()
    snapshots = [build_warehouse(tmp_path / f"{seed}.db", seed=seed) for seed in (42, 73)]
    matches, verbatim = Counter(), Counter()
    for sql, contract in plans.items():
        previous = verify_sql(sql, contract)
        assert previous.passed
        original = [_values(p, sql) for p in snapshots]
        for removed, mutant in _remove_one_filter(sql):
            verdict = verify_sql(mutant, contract, previous)
            assert not verdict.passed, (contract.metric, removed)
            assert any(hunk.lost for hunk in verdict.changes), (contract.metric, removed)

            # Independent offline replay, never the application response. Deliberately
            # require both nonempty execution and a proven change of obligation.
            modified = [_values(p, mutant) for p in snapshots]
            assert all(modified)
            matches[
                tuple(
                    same_rows(x, y, ordered=True) for x, y in zip(original, modified, strict=True)
                )
            ] += 1
            verbatim[tuple(x == y for x, y in zip(original, modified, strict=True))] += 1

    assert len(plans) == 49 and matches.total() == 210
    print("EX matches (seed 42, 73)", matches, "exact values", verbatim)
    assert matches == {(False, False): 165, (True, False): 2, (False, True): 2, (True, True): 41}
    assert verbatim == {(False, False): 167, (False, True): 2, (True, True): 41}
