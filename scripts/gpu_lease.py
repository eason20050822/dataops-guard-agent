"""Cooperate with sibling experiments using existence + an OS-level file lock."""

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

# The lock is shared by repositories, not a file in this checkout.
GPU_LOCK = Path(__file__).resolve().parents[2] / ".gpu_infer.lock"
INTERVAL = 15


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _exclusive(fd: int) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def gpu_lease(path: Path = GPU_LOCK) -> Iterator[dict]:
    marker = f"{os.getpid()} {uuid4().hex}".encode("ascii")
    started = time.monotonic()
    polls = 0
    while True:
        try:
            fd = os.open(
                path, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600
            )
            break
        except FileExistsError:
            if polls % 20 == 0:
                print("GPU occupied. Waiting at 15-second intervals.", flush=True)
            polls += 1
            time.sleep(INTERVAL)

    record = {}
    try:
        if os.write(fd, marker) != len(marker):
            raise OSError("GPU lease marker is incomplete")
        _exclusive(fd)
        record.update(
            acquired_utc=_timestamp(),
            waited_ms=round((time.monotonic() - started) * 1000, 3),
            polls=polls,
            interval_seconds=INTERVAL,
        )
        print("GPU lease acquired", record, flush=True)
        yield record
    finally:
        owned = os.fstat(fd)
        os.close(fd)
        if (
            path.is_symlink()
            or not path.is_file()
            or not os.path.samestat(owned, path.stat())
            or path.read_bytes() != marker
        ):
            raise RuntimeError("GPU lease changed ownership. The file was left intact.")
        path.unlink()
        record["released_utc"] = _timestamp()
        print("GPU lease released", record["released_utc"], flush=True)
