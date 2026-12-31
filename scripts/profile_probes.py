"""Measure paired SQLite overhead independently of model generation and retry counts."""

import argparse
import json
import math
import random
import sqlite3
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from backend.contracts.models import SemanticContract
from backend.contracts.probes import parallel_read
from backend.contracts.verifier import verify_sql
from backend.eval.v3.integrity import PROJECT, ROOT, check_policy, digest, sha, write_json
from backend.eval.v3.statistics import DRAWS, percentile
from backend.guardrails import execute_readonly
from backend.warehouse import ensure_warehouse

DATA = PROJECT / "frontend/public/data/contracts.json"
OUTPUT = ROOT / "probe_cost.json"
ROUNDS = 8
SEED = 315
BOOTSTRAP_SEED = 20270101


def inputs():
    """One representative of each distinct, approved multi-table SQL text."""
    rows = {}
    for rid, audit in json.loads(DATA.read_bytes())["byRun"].items():
        step = audit["attempts"][-1]
        if not step["probes"] or step["probes"][0]["kind"] != "fanout":
            continue
        if step["status"] != "accepted":
            raise ValueError("Unaccepted query in cost study")
        text = step["sql"]
        rows.setdefault(text, (rid, SemanticContract.model_validate(audit["contract"])))
    return rows


def run_pair(path, verdict, contract, probe_first):
    def plain():
        start = perf_counter_ns()
        rows = execute_readonly(path, verdict.safe)
        return rows, round((perf_counter_ns() - start) / 1e6, 3)

    def paired():
        start = perf_counter_ns()
        rows, (probe,), wait = parallel_read(path, verdict, contract)
        return rows, round((perf_counter_ns() - start) / 1e6, 3), probe, wait

    if probe_first:
        y, with_probe, probe, wait = paired()
        x, base = plain()
    else:
        x, base = plain()
        y, with_probe, probe, wait = paired()
    if x != y or probe.state not in {"ok", "invariant"}:
        raise ValueError("The execution arms are not comparable")
    return [base, with_probe, probe.elapsed_ms, wait]


def _median_ci(deltas):
    """Sample whole queries, keeping all paired repetitions inside their query."""
    rng = random.Random(BOOTSTRAP_SEED)
    simulations = sorted(median(rng.choice(deltas) for _ in deltas) for _ in range(DRAWS))
    return [round(percentile(simulations, q), 3) for q in (0.025, 0.975)]


def report(rows):
    differences, relative, plain, probes, paired, waits = [], [], [], [], [], []
    for r in rows:
        values = r["samples"]
        if len(values) != ROUNDS:
            raise ValueError("Incomplete pairs")
        for a, b, c, d in values:
            if not all(math.isfinite(x) for x in (a, b, c, d)) or not (
                a > 0 and b > 0 and 0 < c <= b + 0.001 and 0 <= d <= b + 0.001
            ):
                raise ValueError("Invalid performance measurement")
        differences.append(median(b - a for a, b, _, _ in values))
        relative.append(median((b - a) / a * 100 for a, b, _, _ in values))
        plain.append(median(x[0] for x in values))
        paired.append(median(x[1] for x in values))
        probes.append(median(x[2] for x in values))
        waits.append(median(x[3] for x in values))

    def distribution(values):
        ordered = sorted(values)
        return {"p50": round(median(ordered), 3), "p95": round(percentile(ordered, 0.95), 3)}

    return {
        "unique_joins": len(rows),
        "pairs": len(rows) * ROUNDS,
        "plain_ms": distribution(plain),
        "parallel_ms": distribution(paired),
        "paired_delta_ms": distribution(differences),
        "paired_delta_pct": distribution(relative),
        "bootstrap": {
            "seed": BOOTSTRAP_SEED,
            "draws": DRAWS,
            "unit": "distinct_sql",
            "paired_median_ci95_ms": _median_ci(differences),
            "paired_median_ci95_pct": _median_ci(relative),
        },
        "counter_ms": distribution(probes),
        "tail_wait_ms": distribution(waits),
    }


def design(bank):
    return {
        "policy": check_policy(),
        "input_sha256": digest(DATA),
        "seed": SEED,
        "rounds": ROUNDS,
        "columns": ["plain_ms", "parallel_ms", "counter_ms", "tail_wait_ms"],
        "rows": [{"id": rid, "sql_sha256": sha(sql.encode())} for sql, (rid, _) in bank.items()],
    }


def collect():
    bank = inputs()
    record = design(bank)
    record.update(python=sys.version.split()[0], sqlite=sqlite3.sqlite_version)
    rng = random.Random(SEED)
    with TemporaryDirectory() as tmp:
        path = ensure_warehouse(Path(tmp) / "warehouse.sqlite3")
        plans = []
        for idx, (sql, (_, contract)) in enumerate(bank.items()):
            verdict = verify_sql(sql, contract)
            if not verdict.passed:
                raise ValueError("Unverified query")
            run_pair(path, verdict, contract, probe_first=bool(idx % 2))
            record["rows"][idx]["samples"] = []
            plans.append((idx, verdict, contract))
        for iteration in range(ROUNDS):
            rng.shuffle(plans)
            for idx, verdict, contract in plans:
                sample = run_pair(path, verdict, contract, probe_first=bool((iteration + idx) % 2))
                record["rows"][idx]["samples"].append(sample)
    record["summary"] = report(record["rows"])
    return record


def verify(record):
    expected = design(inputs())
    expected_rows = expected.pop("rows")
    if any(record[k] != v for k, v in expected.items()):
        raise ValueError("Profile inputs changed")
    for row, source in zip(record["rows"], expected_rows, strict=True):
        if row["id"] != source["id"] or row["sql_sha256"] != source["sql_sha256"]:
            raise ValueError("Unmatched query")
    if record["summary"] != report(record["rows"]):
        raise ValueError("Profile summary drift")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.loads(OUTPUT.read_bytes()) if args.check else collect()
    verify(result)
    if not args.check:
        write_json(args.output, result)
    print(result["summary"])


if __name__ == "__main__":
    main()
