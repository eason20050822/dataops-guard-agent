"""Append-only decision metadata. Never persist raw prompts, generated SQL or rows here."""

import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from backend.models import Audit


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                """CREATE TABLE IF NOT EXISTS audit_events (
                sequence INTEGER PRIMARY KEY,
                id TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL, created_at TEXT NOT NULL,
                decision TEXT NOT NULL, layer TEXT NOT NULL, code TEXT NOT NULL,
                message TEXT NOT NULL, fingerprint TEXT NOT NULL)"""
            )

    def record(
        self,
        run_id: str,
        question: str,
        decision: str,
        layer: str,
        code: str,
        message: str,
    ) -> Audit:
        event = Audit(
            id=uuid4().hex,
            run_id=run_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            decision=decision,
            layer=layer,
            code=code,
            message=message,
            fingerprint=hashlib.sha256(question.encode("utf-8", errors="replace")).hexdigest()[:16],
        )
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute(
                """INSERT INTO audit_events (id,run_id,created_at,decision,layer,code,message,fingerprint)
                VALUES (:id,:run_id,:created_at,:decision,:layer,:code,:message,:fingerprint)""",
                event.model_dump(),
            )
        return event

    def recent(self, limit: int = 50) -> list[Audit]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT id,run_id,created_at,decision,layer,code,message,fingerprint
                FROM audit_events ORDER BY sequence DESC LIMIT ?""",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [Audit(**dict(row)) for row in rows]
