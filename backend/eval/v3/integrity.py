"""Content pins work both in a full checkout and in shallow CI clones."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

from backend.eval.v3.judge import REFERENCES
from backend.eval.v3.study import HOLDOUT, ROOT

PROJECT = ROOT.parents[2]
TAG = "v3-semantic-contract-freeze"
MANIFEST = ROOT / "freeze.json"
ARCHIVE = ROOT / "results.json"
DIGEST = ROOT / "results.sha256"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(path: Path) -> str:
    return sha(path.read_bytes())


def write_json(path: Path, obj) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def policy_files() -> list[Path]:
    files = []
    for name in [
        "agent",
        "contracts",
        "analysis",
        "guardrails",
        "llm",
        "memory",
        "semantic_layer",
        "warehouse",
        "eval/v3",
    ]:
        files.extend((PROJECT / "backend" / name).rglob("*.py"))
    files.extend(
        PROJECT / name
        for name in [
            "backend/models.py",
            "backend/config.py",
            "backend/eval/real_llm.py",
            "backend/eval/scoring.py",
            "backend/eval/v3/multiturn_red.json",
            "scripts/run_local_qwen.py",
            "scripts/run_v3_qwen.py",
            "scripts/gpu_lease.py",
            "docs/V3_PROTOCOL.md",
            "requirements.txt",
            "requirements-dev.txt",
        ]
    )
    for pattern in (
        "test_contract_*.py",
        "test_gpu_lease.py",
        "test_progressive_red.py",
        "test_v3_study.py",
    ):
        files.extend((PROJECT / "tests").glob(pattern))
    return sorted(files, key=lambda x: x.as_posix())


def fingerprints() -> dict:
    return {p.relative_to(PROJECT).as_posix(): digest(p) for p in policy_files()}


def check_policy() -> str:
    manifest = json.loads(MANIFEST.read_bytes())
    if manifest["tag"] != TAG or fingerprints() != manifest["policy"]:
        raise ValueError("Frozen policy drift. Create a new study version.")
    for path, expected in manifest["prior"].items():
        if digest(PROJECT / path) != expected:
            raise ValueError(f"Historical artifact changed: {path}")
    return digest(MANIFEST)


def pin() -> dict:
    return {
        "tag": TAG,
        "manifest_sha256": check_policy(),
        "questions_sha256": digest(HOLDOUT),
        "gold_sha256": digest(REFERENCES),
    }


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=PROJECT)


def provenance() -> dict:
    """Before inference require a real freeze tag followed by a separate question commit."""
    paths = [p.relative_to(PROJECT).as_posix() for p in (HOLDOUT, REFERENCES)]
    frozen = _git("rev-parse", "--verify", TAG + "^{commit}").decode().strip()
    sealed = _git("log", "-1", "--format=%H", "--", *paths).decode().strip()
    if not re.fullmatch("[a-f0-9]{40}", sealed) or frozen == sealed:
        raise ValueError("Expected independent study commits")
    _git("merge-base", "--is-ancestor", frozen, sealed)
    _git("merge-base", "--is-ancestor", sealed, "HEAD")
    if _git("ls-tree", "-r", "--name-only", frozen, "--", *paths):
        raise ValueError("Holdout must be authored after the freeze")
    for revision, path in [(frozen, MANIFEST), (sealed, HOLDOUT), (sealed, REFERENCES)]:
        relative = path.relative_to(PROJECT).as_posix()
        if _git("show", f"{revision}:{relative}") != path.read_bytes():
            raise ValueError(f"Uncommitted experiment inputs: {relative}")
    return {**pin(), "freeze_commit": frozen, "seal_commit": sealed}


def read_archive() -> dict:
    file = ARCHIVE.read_bytes()
    if DIGEST.read_text(encoding="ascii").strip() != f"{sha(file)}  {ARCHIVE.name}":
        raise ValueError("Published archive digest mismatch")
    return json.loads(file)
