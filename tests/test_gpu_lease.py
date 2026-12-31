"""No GPU required. The launcher is isolated behind its process boundary."""

import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

from scripts import gpu_lease as locks
from scripts import run_local_qwen as launcher


def test_path_is_shared_with_sibling_repositories():
    assert locks.GPU_LOCK == Path(__file__).resolve().parents[2] / ".gpu_infer.lock"


def test_occupied_waits_exactly_fifteen_seconds_without_stealing(tmp_path, monkeypatch):
    path = tmp_path / ".gpu_infer.lock"
    path.write_bytes(b"other owner")
    waits = []

    def release(seconds):
        assert path.read_bytes() == b"other owner"
        waits.append(seconds)
        if len(waits) == 2:
            path.unlink()

    monkeypatch.setattr(locks.time, "sleep", release)
    with locks.gpu_lease(path) as entry:
        assert path.is_file() and waits == [15, 15] and entry["polls"] == 2
        assert "released_utc" not in entry
    assert not path.exists()
    assert datetime.fromisoformat(entry["acquired_utc"]) <= datetime.fromisoformat(
        entry["released_utc"]
    )


def test_partial_startup_failure_also_releases(tmp_path, monkeypatch):
    path = tmp_path / "lease"

    def failing_lock(fd):
        raise OSError("test refusal")

    monkeypatch.setattr(locks, "_exclusive", failing_lock)
    with pytest.raises(OSError), locks.gpu_lease(path):
        pytest.fail()
    assert not path.exists()


def test_never_delete_another_owners_marker(tmp_path, monkeypatch):
    path = tmp_path / "lease"
    close = os.close

    def replaced_after_close(fd):
        close(fd)
        path.unlink()
        path.write_bytes(b"another owner's lease")

    with monkeypatch.context() as patch:
        patch.setattr(locks.os, "close", replaced_after_close)
        with pytest.raises(RuntimeError), locks.gpu_lease(path):
            pass
    assert path.read_bytes() == b"another owner's lease"


def test_loopback_cannot_start_or_finish_outside_the_lease(tmp_path, monkeypatch):
    path = tmp_path / "lease"
    events = []

    @contextmanager
    def child(*args):
        assert path.exists()
        events.append("started")
        try:
            yield object()
        finally:
            assert path.exists()
            events.append("stopped")

    monkeypatch.setattr(launcher, "gpu_lease", lambda: locks.gpu_lease(path))
    monkeypatch.setattr(launcher, "_server", child)
    runtime = {}
    with (
        pytest.raises(KeyboardInterrupt),
        launcher.loopback(tmp_path, tmp_path, "test", 0, runtime),
    ):
        assert path.exists() and "gpu_lease" in runtime
        raise KeyboardInterrupt
    assert events == ["started", "stopped"]
    assert not path.exists() and "released_utc" in runtime["gpu_lease"]
