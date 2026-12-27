"""Fault-inject the SQLite build and its atomic handoff, without timing real workers."""

import errno
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import warehouse
from backend.warehouse import generator


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    path = tmp_path_factory.mktemp("good") / "warehouse.sqlite"
    return warehouse.build_warehouse(path, seed=73).read_bytes()


def test_first_build_can_retry_after_a_partially_written_transaction(tmp_path, monkeypatch):
    path = tmp_path / "warehouse.sqlite"

    def interrupted(db, _seed):
        db.execute("INSERT INTO products VALUES (1,'X','商品','数码',1)")
        assert not path.exists()
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(warehouse, "populate", interrupted)
        with pytest.raises(sqlite3.OperationalError, match="disk full"):
            warehouse.ensure_warehouse(path)
    assert not list(tmp_path.iterdir())
    assert all(warehouse.stats(warehouse.ensure_warehouse(path)).values())
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("loaded_days", [0, 60])
def test_incomplete_generation_cannot_publish_or_replace(
    tmp_path, snapshot, monkeypatch, loaded_days
):
    path = tmp_path / "warehouse.sqlite"
    if loaded_days:
        path.write_bytes(snapshot)
    # A clean early return after 60 days already left rows in all eight tables.
    monkeypatch.setattr(generator, "DAYS", generator.DAYS[:loaded_days])
    initialize = warehouse.build_warehouse if loaded_days else warehouse.ensure_warehouse
    with pytest.raises(RuntimeError, match="Incomplete generated warehouse"):
        initialize(path)
    assert list(tmp_path.iterdir()) == ([path] if loaded_days else [])
    if loaded_days:
        assert path.read_bytes() == snapshot


def test_existing_calendar_gap_is_detected_even_when_total_count_is_unchanged(tmp_path, snapshot):
    path = tmp_path / "incomplete.sqlite"
    path.write_bytes(snapshot)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            UPDATE daily_traffic SET traffic_date='2026-01-01'
            WHERE traffic_date='2024-02-29' AND region='华南' AND channel='自然'
        """)
        assert db.total_changes == 1
    original = path.read_bytes()
    for initialize in (warehouse.ensure_warehouse, warehouse.build_warehouse):
        with pytest.raises(ValueError, match="Not a complete"):
            initialize(path)
        assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "statement, message",
    [
        (
            "PRAGMA foreign_keys=OFF; INSERT INTO refunds VALUES (1,1,'2025-01-01',1,'无理由');",
            "Orphaned records",
        ),
        (
            "PRAGMA ignore_check_constraints=ON; INSERT INTO products VALUES (1,'X','商品','数码',-1);"
            "PRAGMA ignore_check_constraints=OFF;",
            "integrity check failed",
        ),
    ],
)
def test_invalid_staging_data_never_becomes_visible(tmp_path, monkeypatch, statement, message):
    monkeypatch.setattr(warehouse, "populate", lambda db, seed: db.executescript(statement))
    with pytest.raises(RuntimeError, match=message):
        warehouse.ensure_warehouse(tmp_path / "warehouse.sqlite")
    assert not list(tmp_path.iterdir())


@pytest.fixture
def staged(tmp_path, snapshot, monkeypatch):
    # Reuse a real, checked image for publication tests. Make the staged version
    # distinct from the existing database, so a silent replacement is detectable.
    def stage(temp, seed):
        temp.write_bytes(snapshot)
        with closing(sqlite3.connect(temp)) as db, db:
            db.execute("UPDATE campaigns SET spend = spend + 1 WHERE campaign_id = 1")

    monkeypatch.setattr(warehouse, "_create", stage)
    return tmp_path / "warehouse.sqlite"


def test_replace_failure_preserves_previous_image_and_removes_staging(
    staged, snapshot, monkeypatch
):
    staged.write_bytes(snapshot)

    def fail(source, destination):
        assert source.read_bytes() != destination.read_bytes()
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(warehouse, "os", SimpleNamespace(name=os.name, replace=fail))
    with pytest.raises(OSError) as exc:
        warehouse.build_warehouse(staged)
    assert exc.value.errno == errno.ENOSPC
    assert staged.read_bytes() == snapshot
    assert list(staged.parent.iterdir()) == [staged]


def test_completed_snapshot_appearing_during_generation_wins(staged, snapshot, monkeypatch):
    stage = warehouse._create

    def publish_first(temp, seed):
        stage(temp, seed)
        staged.write_bytes(snapshot)

    monkeypatch.setattr(warehouse, "_create", publish_first)
    assert warehouse.ensure_warehouse(staged) == staged
    assert staged.read_bytes() == snapshot
    assert list(staged.parent.iterdir()) == [staged]


@pytest.mark.parametrize("platform, primitive", [("nt", "rename"), ("posix", "link")])
@pytest.mark.parametrize("winner", ["valid", "foreign", "empty"])
def test_publication_race_reuses_only_a_valid_winner(
    staged, snapshot, monkeypatch, winner, platform, primitive
):
    contents = {"valid": snapshot, "foreign": b"unrelated", "empty": b""}[winner]

    def lose_race(source, destination):
        assert not destination.exists() and source.read_bytes() != contents
        destination.write_bytes(contents)
        raise FileExistsError(errno.EEXIST, "another process won publication")

    # Stub only this module's publication primitive. No system-wide os hooks.
    methods = SimpleNamespace(name=platform, **{primitive: lose_race})
    monkeypatch.setattr(warehouse, "os", methods)
    if winner == "valid":
        assert warehouse.ensure_warehouse(staged) == staged
    else:
        with pytest.raises(FileExistsError if winner == "empty" else ValueError):
            warehouse.ensure_warehouse(staged)
    assert staged.read_bytes() == contents
    assert list(staged.parent.iterdir()) == [staged]


def test_dangling_link_is_rejected_before_any_write(tmp_path, monkeypatch):
    target = tmp_path / "unresolved"
    # Emulate a missing symlink target even on Windows hosts without symlink privileges.
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == target or original(p))
    with pytest.raises(ValueError, match="symlink"):
        warehouse.ensure_warehouse(target)
    assert not list(tmp_path.iterdir())
