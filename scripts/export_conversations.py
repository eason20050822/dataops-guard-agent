"""Record three fixed conversations. Do not import local sessions or call a provider."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.agent.engine import Agent
from backend.config import ROOT, Settings
from backend.llm import LLMClient
from scripts.export_demo import PUBLIC, publish


def record() -> list:
    cases = json.loads((ROOT / "backend/eval/conversations.json").read_text(encoding="utf8"))
    recordings = []
    with TemporaryDirectory() as tmp:
        engine = Agent(Settings(Path(tmp)), LLMClient(mode="local"))
        for group in cases[:3]:
            key = group["id"]
            turns = []
            for idx, step in enumerate(group["turns"], 1):
                question = step["question"]
                run = engine.ask(question, session_id="demo-" + key, memory=False)
                if "block" in step:
                    if run.status != "blocked" or run.audit.code != step["block"] or run.sql:
                        raise ValueError(f"Unsafe replay in {key}")
                elif run.status != "completed" or not run.conversation.committed:
                    raise ValueError(f"Failed to record {key} turn {idx}")
                # Preserve the original v2 recording schema. v3 audits ship separately.
                turns.append(
                    {
                        "id": f"{key}-{idx}",
                        "question": question,
                        "run": run.model_dump(exclude={"contract_audit"}),
                    }
                )
            recordings.append({"id": key, "title": group["title"], "turns": turns})
    return recordings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    groups = record()
    publish(PUBLIC / "conversations.json", groups, check=args.check, refresh=False)
    print(f"{len(groups)} dialogues, {sum(len(g['turns']) for g in groups)} verified turns")


if __name__ == "__main__":
    main()
