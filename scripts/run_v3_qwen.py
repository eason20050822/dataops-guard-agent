"""Collect a fresh, balanced 7B study. Use an unused local directory for every run."""

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import Settings
from backend.eval.real_llm import MODEL, MODEL_SHA256
from backend.eval.v3.challenges import challenges
from backend.eval.v3.integrity import PROJECT, digest, provenance, write_json
from backend.eval.v3.judge import answers, score
from backend.eval.v3.redteam import replay as replay_red
from backend.eval.v3.replay import verify
from backend.eval.v3.statistics import summary
from backend.eval.v3.study import order, prepare, questions, trial
from backend.llm import LLMClient
from backend.warehouse import stats
from scripts.run_local_qwen import loopback, sha256

DEFAULTS = PROJECT.parent / ".local" / "hop"


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def append(log, obj: dict) -> None:
    log.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n")
    log.flush()
    os.fsync(log.fileno())


def collect(args: argparse.Namespace) -> None:
    source = provenance()
    bank = questions()
    server = args.server.resolve(strict=True)
    model = args.model.resolve(strict=True)
    model_hash = sha256(model)
    if model_hash != MODEL_SHA256:
        raise ValueError("Unexpected model. This protocol requires the same Qwen 7B GGUF.")
    if args.gpu_layers <= 0:
        raise ValueError("A GPU-backed runtime is required.")
    folder = args.output.resolve()
    folder.mkdir(exist_ok=False, parents=True)
    runtime = {"sqlite": sqlite3.sqlite_version, "python": sys.version.split()[0]}
    raw = {
        "source": source,
        "model": {"name": MODEL, "sha256": model_hash, "bytes": model.stat().st_size},
        "runtime": runtime,
        "cases": [],
    }
    with TemporaryDirectory() as tmp:
        agent = Agent(Settings(Path(tmp)), LLMClient(mode="local"))
        raw["warehouse"] = stats(agent.warehouse)
        if sum(raw["warehouse"].values()) != 75_306:
            raise ValueError("Unexpected warehouse")
        items = [prepare(agent, q) for q in bank]
        raw["started_utc"] = timestamp()
        write_json(
            folder / "inputs.json", {**raw, "cases": [x.describe(i) for i, x in enumerate(items)]}
        )
        sequence = 0
        with (
            (folder / "responses.jsonl").open("x", encoding="utf-8", newline="\n") as log,
            (folder / "trials.jsonl").open("x", encoding="utf-8", newline="\n") as trials,
            loopback(server, model, args.device, args.gpu_layers, runtime) as http,
        ):

            def complete(payload: dict) -> dict:
                nonlocal sequence
                sequence += 1
                stamp = timestamp()
                start = time.perf_counter()
                response = http.post("/v1/chat/completions", json=payload)
                latency = round((time.perf_counter() - start) * 1000, 3)
                call = {
                    "sequence": sequence,
                    "start_utc": stamp,
                    "end_utc": timestamp(),
                    "latency_ms": latency,
                    "request": payload,
                    "response": response.raise_for_status().json(),
                }
                append(log, call)
                return call

            for index, item in enumerate(items):
                row = {**item.describe(index), "arms": {}}
                for arm in order(index):
                    result = trial(agent.warehouse, item, arm, complete)
                    row["arms"][arm] = result
                    append(trials, {"id": item.case.id, "arm": arm, "run": result})
                    print(
                        f"{index + 1:02d}/30 {item.case.id} {arm} • {len(result['calls'])} calls • "
                        f"{sequence} cumulative",
                        flush=True,
                    )
                raw["cases"].append(row)
    raw["finished_utc"] = timestamp()
    write_json(folder / "collected.json", raw)
    print("Server stopped, lease released. Collection complete.", flush=True)


def evaluate(folder: Path) -> None:
    """Only after releasing the GPU do we read references or execute any shadow candidates."""
    raw = json.loads((folder / "collected.json").read_bytes())
    if not raw["runtime"]["stopped"] or raw["source"] != provenance():
        raise ValueError("Service or source mismatch")
    with TemporaryDirectory() as tmp:
        agent = Agent(Settings(Path(tmp)), LLMClient(mode="local"))
        gold = answers(agent.warehouse, questions())
        score(agent.warehouse, raw["cases"], gold)
        raw["lab"] = challenges(agent.warehouse)
    raw["red"] = replay_red()
    raw["summary"] = summary(raw["cases"])
    count = verify(raw, git=True)
    output = folder / "results.json"
    write_json(output, raw)
    with (folder / "results.sha256").open("x", encoding="ascii", newline="\n") as stream:
        stream.write(f"{digest(output)}  {output.name}\n")
    print("Verified", count, "fresh calls in", output, flush=True)
    for key, split in raw["summary"]["splits"].items():
        print(
            key,
            {arm: (r["correct"], r["rescued"], r["retried"]) for arm, r in split["arms"].items()},
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, default=DEFAULTS / "llama" / "llama-server.exe")
    parser.add_argument("--model", type=Path, default=DEFAULTS / (MODEL + ".gguf"))
    parser.add_argument("--device", default="Vulkan0")
    parser.add_argument("--gpu-layers", type=int, default=99)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--score-only",
        action="store_true",
        help="Re-score a complete local collection without launching a model",
    )
    args = parser.parse_args()
    if not args.score_only:
        collect(args)
    evaluate(args.output)


if __name__ == "__main__":
    main()
