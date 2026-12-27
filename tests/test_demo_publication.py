"""An offline re-export must leave valid public evidence untouched."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

from scripts.export_demo import PUBLIC, publish


@pytest.fixture
def snapshots():
    old = json.loads((PUBLIC / "demo.json").read_bytes())
    fresh = deepcopy(old)
    for item in fresh["examples"] + fresh["attacks"]:
        run = item["run"]
        run["id"] = run["audit"]["run_id"] = uuid4().hex
        run["audit"]["id"] = uuid4().hex
        run["audit"]["created_at"] = "2026-11-01T00:00:00+00:00"
        run["stages"][0]["elapsed_ms"] += 1
        run["elapsed_ms"] = round(sum(s["elapsed_ms"] for s in run["stages"]), 2)
    return old, fresh


def _save(file, body, *, check=False, refresh=False):
    publish(file, body, check=check, refresh=refresh)


def test_default_reexport_keeps_existing_trace_bytes_and_refresh_replaces_them(tmp_path, snapshots):
    original, fresh = snapshots
    path = tmp_path / "demo.json"
    before = deepcopy(fresh)
    _save(path, original)
    text = path.read_bytes()
    _save(path, fresh, check=True)
    _save(path, fresh)
    assert path.read_bytes() == text
    _save(path, fresh, refresh=True)
    assert json.loads(path.read_bytes()) == before
    assert fresh == before
    assert path.read_bytes() != text
    _save(path, original, check=True)


@pytest.mark.parametrize(
    "change",
    [
        "audit_link",
        "fingerprint",
        "time",
        "total",
        "negative",
        "trace_id",
        "duplicated",
        "missing_id",
        "sql",
        "row",
        "order",
        "elapsed_column",
        "redaction",
        "invalid",
    ],
)
def test_damaged_or_changed_replays_fail_without_writing_and_recover_on_export(
    tmp_path, snapshots, change
):
    original, fresh = snapshots
    path = tmp_path / "demo.json"
    old = original["examples"][0]["run"]
    row = old["rows"][0]
    if change == "audit_link":
        old["audit"]["run_id"] = uuid4().hex
    elif change == "fingerprint":
        old["audit"]["fingerprint"] = "f" * 16
    elif change == "time":
        old["audit"]["created_at"] = "not a timestamp"
    elif change == "total":
        old["elapsed_ms"] += 10
    elif change == "negative":
        old["stages"][0]["elapsed_ms"] = -1.0
        old["elapsed_ms"] = round(sum(s["elapsed_ms"] for s in old["stages"]), 2)
    elif change == "trace_id":
        old["audit"]["id"] = "invalid"
    elif change == "duplicated":
        old["audit"]["id"] = original["attacks"][0]["run"]["audit"]["id"]
    elif change == "missing_id":
        del old["audit"]["id"]
    elif change == "sql":
        old["sql"] = "SELECT 0 AS n"
    elif change == "row":
        row["净GMV"] += 0.01
    elif change == "order":
        old["rows"][0] = dict(reversed(list(row.items())))
    elif change == "elapsed_column":
        row["elapsed_ms"] = 3
        fresh["examples"][0]["run"]["rows"][0]["elapsed_ms"] = 2
    elif change == "redaction":
        original["attacks"][0]["run"]["question"] = "altered refusal"
    stale = b"{" if change == "invalid" else json.dumps(original, ensure_ascii=False).encode()
    path.write_bytes(stale)
    with pytest.raises(SystemExit, match="Stale recording"):
        _save(path, fresh, check=True)
    assert path.read_bytes() == stale
    _save(path, fresh)
    assert json.loads(path.read_bytes()) == fresh
    _save(path, fresh, check=True)


def test_check_missing_and_failed_atomic_replace_leave_previous_data_in_place(
    tmp_path, monkeypatch
):
    path = tmp_path / "eval.json"
    with pytest.raises(SystemExit, match="Stale recording"):
        _save(path, {"version": "old"}, check=True)
    assert not path.exists()
    _save(path, {"version": "old"})

    def interrupt(self, target):
        assert self.parent == path.parent and target == path
        raise OSError("interrupted publication")

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(OSError, match="interrupted publication"):
        _save(path, {"version": "new"})
    assert json.loads(path.read_bytes()) == {"version": "old"}
    assert list(tmp_path.iterdir()) == [path]


def test_eval_fields_named_like_trace_metadata_are_always_compared(tmp_path):
    path = tmp_path / "eval.json"
    _save(path, {"fingerprint": "demo", "id": "r1", "elapsed_ms": 41})
    with pytest.raises(SystemExit, match="Stale recording"):
        _save(path, {"fingerprint": "demo", "id": "r2", "elapsed_ms": 42}, check=True)
