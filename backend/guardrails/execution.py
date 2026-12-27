"""Separate SQLite sandbox for every query, including retries and corrections."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from .policy import FUNCTIONS, PRIVATE_COLUMNS, TABLES, GuardViolation
from .sql import guard_sql

_MAX_RESULT_BYTES = 1_048_576
_MAX_VM_STEPS = 25_000_000
_CALLBACK_INTERVAL = 1_000


class _Authorizer:
    """Deny by default. SQLite resolves aliases/views to their physical columns."""

    denial: GuardViolation | None = None

    def __call__(
        self,
        action: int,
        first: str | None,
        second: str | None,
        database: str | None,
        source: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        name = (second or "").lower()
        if action == sqlite3.SQLITE_FUNCTION and name in FUNCTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            # COUNT(*) may read an empty column with database=None.
            if name in PRIVATE_COLUMNS:
                self.denial = GuardViolation("pii", "private_column", "执行器拒绝读取敏感字段。")
                return sqlite3.SQLITE_DENY
            if database in {"main", None} and (first or "").lower() in TABLES:
                return sqlite3.SQLITE_OK
        self.denial = GuardViolation("sql", "database_denied", "数据库拒绝了未授权的操作。")
        return sqlite3.SQLITE_DENY


def _configure(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA trusted_schema = OFF")
    # Python 3.11+ exposes SQLite runtime limits. The other gates apply on 3.10 too.
    if hasattr(connection, "setlimit"):
        for category, bound in (
            (sqlite3.SQLITE_LIMIT_LENGTH, 262_144),
            (sqlite3.SQLITE_LIMIT_COLUMN, 100),
            (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 4),
            (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100),
            (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
            (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 256),
        ):
            connection.setlimit(category, bound)


def _collect(cursor: sqlite3.Cursor, max_rows: int, deadline: float) -> list[dict]:
    columns = [item[0] for item in cursor.description]
    if len(set(columns)) != len(columns):
        raise sqlite3.OperationalError("查询输出列名重复，请为同名列添加不同的 AS 别名。")
    size = 2  # JSON array brackets
    rows = []
    for record in cursor:
        if monotonic() >= deadline:
            raise TimeoutError("查询超时，请缩小时间范围或简化关联。")
        for value in record:
            if isinstance(value, bytes) or isinstance(value, float) and not math.isfinite(value):
                raise GuardViolation(
                    "sql", "invalid_result", "结果包含不支持的二进制或非有限数值。"
                )
        row = dict(zip(columns, record, strict=True))
        # Account for repeated column labels, escaped characters and UTF-8 text.
        size += len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        size += int(bool(rows))
        if size > _MAX_RESULT_BYTES or len(rows) >= max_rows:
            raise GuardViolation("sql", "result_limit", "结果过大，请缩减列或改用聚合。")
        rows.append(row)
    return rows


def execute_readonly(
    path: Path,
    sql: str,
    *,
    max_rows: int = 200,
    timeout_ms: int = 1_500,
) -> list[dict]:
    """Execute only re-validated SQL. Preserve ordinary SQLite errors for self-healing."""
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 30_000:
        raise ValueError("timeout_ms 必须是 1 至 30000 的整数。")
    safe = guard_sql(sql, max_rows=max_rows)
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=timeout_ms / 1000)) as db:
        _configure(db)
        authorizer = _Authorizer()
        db.set_authorizer(authorizer)
        deadline = monotonic() + timeout_ms / 1000
        steps = 0

        def interrupted() -> bool:
            nonlocal steps
            steps += _CALLBACK_INTERVAL
            return steps >= _MAX_VM_STEPS or monotonic() >= deadline

        db.set_progress_handler(interrupted, _CALLBACK_INTERVAL)
        try:
            return _collect(db.execute(safe), max_rows, deadline)
        except sqlite3.DatabaseError as exc:
            if authorizer.denial:
                raise authorizer.denial from exc
            if str(exc) == "interrupted" or monotonic() >= deadline:
                raise TimeoutError("查询超时或超过运算预算，请缩小时间范围或简化关联。") from exc
            raise
