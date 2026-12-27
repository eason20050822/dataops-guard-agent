"""Create and inspect an immutable, self-contained SQLite demo warehouse."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from .generator import CHANNELS, DAYS, REGIONS, populate
from .schema import APPLICATION_ID, INDEXES, SCHEMA, TABLES, VERSION

__all__ = ["TABLES", "build_warehouse", "ensure_warehouse", "stats"]

_BUILD_LOCK = Lock()


def _reader(path: Path) -> sqlite3.Connection:
    # as_uri escapes spaces, Unicode and '#' without interpolating user-controlled options.
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def stats(path: Path) -> dict[str, int]:
    """Return physical row counts without creating a database on a path typo."""
    with closing(_reader(Path(path))) as db:
        return {
            table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES
        }


def _has_rows(db: sqlite3.Connection) -> bool:
    return all(db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone() for name in TABLES)


def _complete_calendar(db: sqlite3.Connection) -> bool:
    # Traffic is written last for each day. An early but clean return can leave
    # all tables populated, with a shorter observation horizon than advertised.
    actual = db.execute(
        "SELECT traffic_date, COUNT(*) FROM daily_traffic GROUP BY traffic_date ORDER BY 1"
    )
    width = len(REGIONS) * len(CHANNELS)
    return actual.fetchall() == [(day.isoformat(), width) for day in DAYS]


def _exists(path: Path) -> bool:
    """Check ownership and completeness. Never overwrite a stranger's SQLite file."""
    if path.is_symlink():
        raise ValueError(f"Refusing to initialize a symlink: {path}")
    if not path.exists() or path.stat().st_size == 0:
        return False
    try:
        with closing(_reader(path)) as db:
            app = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if app == APPLICATION_ID and version == VERSION:
                if _has_rows(db) and _complete_calendar(db):
                    return True
    except sqlite3.DatabaseError as error:
        raise ValueError(f"Unreadable warehouse: {path}") from error
    raise ValueError(f"Not a complete DataOps v{VERSION} warehouse: {path}")


def _create(temp: Path, seed: int) -> None:
    with closing(sqlite3.connect(temp)) as db:
        db.executescript(SCHEMA)
        with db:
            populate(db, seed)
        db.executescript(INDEXES)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Orphaned records in generated warehouse")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError("Warehouse integrity check failed")
        if not _has_rows(db) or not _complete_calendar(db):
            raise RuntimeError("Incomplete generated warehouse")


def _initialize(path: Path, seed: int, *, replace: bool) -> Path:
    # Serialize threads in one process. Concurrent workers may build private staging
    # files, but only the first one publishes a new path. No reader sees a partial DB.
    with _BUILD_LOCK:
        if _exists(path) and not replace:
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent, prefix=".staging-") as directory:
            temp = Path(directory) / "warehouse.sqlite"
            _create(temp, seed)
            if path.exists():
                if not _exists(path) or replace:
                    os.replace(temp, path)
            else:
                try:
                    if os.name == "nt":
                        os.rename(temp, path)  # Fails on Windows if another worker won.
                    else:
                        os.link(temp, path)  # Atomic publication without overwriting.
                except FileExistsError:
                    if not _exists(path):
                        raise
        return path


def ensure_warehouse(path: Path) -> Path:
    """Initialize on first use. Later calls reuse the existing snapshot."""
    return _initialize(Path(path), seed=42, replace=False)


def build_warehouse(path: Path, seed: int = 42) -> Path:
    """Explicitly regenerate an owned snapshot with a specified simulation seed."""
    return _initialize(Path(path), seed, replace=True)
