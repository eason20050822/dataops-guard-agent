"""Rebuild every prompt, decision, executable result and statistic without inference."""

import argparse
import math
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval.real_llm import MODEL, MODEL_SHA256
from backend.eval.v3.challenges import challenges, untimed
from backend.eval.v3.integrity import pin, provenance, read_archive
from backend.eval.v3.judge import answers, judge_run
from backend.eval.v3.redteam import replay as replay_red
from backend.eval.v3.statistics import summary
from backend.eval.v3.study import ARMS, prepare, questions, trial
from backend.llm import LLMClient
from backend.warehouse import stats


def _equal(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        # SQLite accumulators can differ by a few ulps between builds.
        return math.isclose(a, b, rel_tol=0.0, abs_tol=1e-7)
    if isinstance(a, list):
        return len(a) == len(b) and all(_equal(s, t) for s, t in zip(a, b, strict=True))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(v, b[k]) for k, v in a.items())
    return a == b


def _timestamp(value: str) -> datetime:
    t = datetime.fromisoformat(value)
    if t.utcoffset() is None or t.utcoffset().total_seconds() != 0:
        raise ValueError("Expected UTC")
    return t


def validate_provenance(archive: dict, *, git: bool) -> None:
    source = archive["source"]
    expected = provenance() if git else pin()
    if (
        any(source[k] != v for k, v in expected.items())
        or any(
            not re.fullmatch(r"[a-f0-9]{40}", source[k]) for k in ("freeze_commit", "seal_commit")
        )
        or source["freeze_commit"] == source["seal_commit"]
    ):
        raise ValueError("Source provenance mismatch")
    runtime = archive["runtime"]
    model = archive["model"]
    lease = runtime["gpu_lease"]
    if not (
        model["name"] == MODEL
        and model["sha256"] == MODEL_SHA256
        and model["bytes"] == 4_683_073_536
        and runtime["stopped"] is True
        and runtime["model_meta"]["n_params"] == 7_615_616_512
        and runtime["seed"] == 0
        and runtime["context"] == 8192
        and runtime["parallel"] == 1
        and runtime["cache_prompt"] is False
        and runtime["gpu_layers"] > 0
        and runtime["device"]
        and re.fullmatch("[a-f0-9]{64}", runtime["server_sha256"])
        and lease["interval_seconds"] == 15
        and lease["polls"] >= 0
        and lease["waited_ms"] >= 0
        and _timestamp(archive["started_utc"])
        <= _timestamp(lease["acquired_utc"])
        <= _timestamp(lease["released_utc"])
        <= _timestamp(archive["finished_utc"])
    ):
        raise ValueError("Invalid runtime or GPU lease evidence")


def validate_telemetry(run: dict) -> None:
    wall = run["wall_ms"]
    if not (math.isfinite(wall) and wall >= sum(c["latency_ms"] for c in run["calls"]) - 1):
        raise ValueError("Invalid trial duration")
    for step in run["attempts"]:
        durations = [p["elapsed_ms"] for p in step["probes"]]
        if not (
            all(math.isfinite(v) and 0 <= v <= wall + 1 for v in [*durations, step["wait_ms"]])
            and step["probe_ms"] == round(sum(durations), 3)
            and (step["probes"] or step["wait_ms"] == 0)
        ):
            raise ValueError("Invalid probe telemetry")


def validate_sequence(archive: dict) -> int:
    runtime = archive["runtime"]
    previous = _timestamp(runtime["gpu_lease"]["acquired_utc"])
    seen = set()
    for row in archive["cases"]:
        if set(row["arms"]) != set(ARMS):
            raise ValueError("Incomplete arm set")
        first = [row["arms"][a]["calls"][0]["request"] for a in ARMS]
        if not first[0] == first[1] == first[2]:
            raise ValueError("Unequal first prompts")
        for arm in row["order"]:
            run = row["arms"][arm]
            validate_telemetry(run)
            for call in run["calls"]:
                start, end = _timestamp(call["start_utc"]), _timestamp(call["end_utc"])
                data = call["response"]
                timings, usage = data["timings"], data["usage"]
                if not (
                    call["sequence"] == len(seen) + 1
                    and data["id"] not in seen
                    and previous <= start <= end
                    and data["system_fingerprint"] == runtime["build"]
                    and timings["cache_n"] == 0
                    and timings["prompt_n"] == usage["prompt_tokens"]
                    and timings["predicted_n"] == usage["completion_tokens"]
                    and timings["predicted_ms"] > 0
                    and timings["prompt_ms"] > 0
                ):
                    raise ValueError(f"Invalid call sequence {row['id']} / {arm}")
                seen.add(data["id"])
                previous = end
    if previous > _timestamp(runtime["gpu_lease"]["released_utc"]):
        raise ValueError("Completion outside GPU lease")
    return len(seen)


def replay_trial(path, item, arm, run, expected) -> None:
    recorded = iter(run["calls"])

    def completion(_request):
        call = next(recorded, None)
        if call is None:
            raise ValueError("Missing response")
        return {k: v for k, v in call.items() if k != "error"}

    actual = trial(path, item, arm, completion)
    if next(recorded, None) is not None:
        raise ValueError("Unused response")
    actual.update(judge_run(path, actual, expected))
    # Wall time and probe times are measured on the original machine. Only the
    # decisions, results and statistical recomputation can be replayed.
    actual["wall_ms"] = run["wall_ms"]
    a, b = untimed(actual), untimed(run)
    if not _equal(a, b):
        keys = [k for k in sorted(set(a) | set(b)) if not _equal(a.get(k), b.get(k))]
        raise ValueError(f"Replay mismatch {item.case.id} / {arm}: {keys}")


def verify(archive: dict, *, git: bool = False) -> int:
    validate_provenance(archive, git=git)
    count = validate_sequence(archive)
    bank = questions()
    with TemporaryDirectory() as folder:
        agent = Agent(Settings(Path(folder)), LLMClient(mode="local"))
        path = agent.warehouse
        if stats(path) != archive["warehouse"] or sum(archive["warehouse"].values()) != 75_306:
            raise ValueError("Warehouse mismatch")
        expected = answers(path, bank)
        for i, (row, q) in enumerate(zip(archive["cases"], bank, strict=True)):
            item = prepare(agent, q)
            desc = item.describe(i)
            gold = expected[q.id]
            desc["expected"] = {
                "values": gold.values,
                "columns": gold.columns,
                "ordered": gold.ordered,
            }
            if not _equal({k: v for k, v in row.items() if k != "arms"}, desc):
                raise ValueError(f"Question, contract or reference mismatch {q.id}")
            for arm in ARMS:
                replay_trial(path, item, arm, row["arms"][arm], gold)
        if not _equal(archive["lab"], challenges(path)):
            raise ValueError("Hand-written lab changed")
    if archive["red"] != replay_red():
        raise ValueError("Progressive safety results changed")
    if not _equal(archive["summary"], summary(archive["cases"])):
        raise ValueError("Paired statistics mismatch")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--git", action="store_true", help="Also verify tag and ancestry in a full clone"
    )
    args = parser.parse_args()
    archive = read_archive()
    calls = verify(archive, git=args.git)
    print(
        f"Verified {calls} responses, 2 separate splits × 15 questions × 3 arms, 10 progressive controls and 4 labs."
    )
    for name, split in archive["summary"]["splits"].items():
        print(name, {arm: split["arms"][arm]["correct"] for arm in ARMS})


if __name__ == "__main__":
    main()
