"""Publish the display fields of the archived paired experiment, never a live endpoint."""

import argparse
import json

from backend.eval.real_llm import ARMS, RESULTS, summary
from scripts.export_demo import PUBLIC, publish


def dashboard(archive: dict) -> dict:
    rows = archive["cases"]
    if summary(rows) != archive["summary"]:
        raise ValueError("Invalid scorecard")
    public = {k: archive[k] for k in ("model", "runtime", "summary", "started_utc", "finished_utc")}
    public["cases"] = []
    for item in rows:
        row = {k: v for k, v in item.items() if k not in ARMS}
        for arm in ARMS:
            source = item[arm]
            calls = []
            for call in source["calls"]:
                response = call["response"]
                choice = response["choices"][0]
                calls.append(
                    {
                        "output": choice["message"]["content"],
                        "finish": choice["finish_reason"],
                        "prompt": response["usage"]["prompt_tokens"],
                        "completion": response["usage"]["completion_tokens"],
                        "ms": call["latency_ms"],
                        "error": call["error"],
                    }
                )
            row[arm] = {**source, "calls": calls}
        public["cases"].append(row)
    return public


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = dashboard(json.loads(RESULTS.read_text(encoding="utf8")))
    publish(PUBLIC / "real-llm.json", data, check=args.check, refresh=False)
    print("Verified", len(data["cases"]), "recorded pairs")


if __name__ == "__main__":
    main()
