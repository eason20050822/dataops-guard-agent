"""Durable few-shot feedback. The caller must execute and verify SQL before saving."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlglot import tokenize
from sqlglot.tokens import TokenType

from backend.guardrails import GuardViolation, check_prompt, guard_sql
from backend.memory.terms import validate_term
from backend.models import Experience
from backend.semantic_layer.search import HybridIndex, normalize

_INIT = Lock()
_RECENT_LIMIT = 500
_MAX_RESULTS = 10
_PUBLIC = "id, question, sql, note, kind, created_at, term, metric_id"
_PREFIX = re.compile(r"^(?:请问|请?(?:帮我|帮忙|查看|查询|看一下|看看|看下|查一下|查下)(?:一下)?)+")
_SUFFIX = re.compile(r"(?:是多少|为多少|有多少|多少)(?:呢|啊)?$")
_TEXT_TOKENS = {TokenType.STRING, TokenType.IDENTIFIER, TokenType.VAR}


def _intent(question: str) -> str:
    """Normalize spelling, not meaning. Keep negation, operators, ranges and decimals."""
    # A quoted product or campaign name may contain meaningful spaces and casing.
    if any(mark in question for mark in "'\"‘’“”"):
        return question.strip()
    text = normalize(question).strip(",。?!: ").rstrip(".")
    text = re.sub(r"(?<!\d)\s+|\s+(?!\d)", "", text)
    text = re.sub(r"(?<![0-9a-z])[:,]|[:,](?![0-9a-z])", "", text)
    text = re.sub(r"(?<!\d)(\d{4})年(?=q[1-4](?!\d))", r"\1", text)
    return _SUFFIX.sub("", _PREFIX.sub("", text))


def conservative_match(question: str, experience: Experience) -> bool:
    """A high retrieval score alone never authorizes SQL reuse."""
    intent = _intent(question)
    return bool(intent) and intent == _intent(experience.question)


def _validate(question: str, sql: str, note: str) -> str:
    check_prompt(question)
    if note:
        check_prompt(note)
    if len(note) > 500:
        raise GuardViolation("intent", "note_length", "记忆备注最多 500 个字符。")
    safe = guard_sql(sql)
    # A legal SELECT can still carry instructions in a label or a string literal.
    for token in tokenize(safe, read="sqlite"):
        if token.token_type in _TEXT_TOKENS and any(c.isalnum() for c in token.text):
            check_prompt(token.text)
    return safe


def _experience(row: sqlite3.Row, score: float = 0.0) -> Experience:
    values = dict(row)
    # Entries may survive a guardrail policy change. Never expose stale, unsafe SQL.
    values["sql"] = _validate(values["question"], values["sql"], values["note"])
    if values["term"] or values["metric_id"]:
        validate_term(values["question"], values["term"], values["metric_id"])
    return Experience(**values, score=score)


class MemoryStore:
    """Only store examples after feedback. No query rows, keys or model output traces."""

    def __init__(self, state_path: Path):
        self.path = Path(state_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _INIT, closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS agent_memories (
                    id TEXT PRIMARY KEY,
                    intent TEXT NOT NULL UNIQUE,
                    question TEXT NOT NULL,
                    sql TEXT NOT NULL,
                    note TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('like', 'correction')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            # Additive migration for v1 stores. Existing SQL remains scoped to exact matches.
            columns = {row[1] for row in db.execute("PRAGMA table_info(agent_memories)")}
            for name in ("term", "metric_id"):
                if name not in columns:
                    db.execute(
                        f"ALTER TABLE agent_memories ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
                    )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS one_term ON agent_memories(term) WHERE term <> ''"
            )
            db.execute("""
                CREATE INDEX IF NOT EXISTS memory_recency
                ON agent_memories(updated_at DESC, id)
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema = OFF")
        return db

    def save(
        self,
        question: str,
        sql: str,
        note: str,
        kind: str,
        *,
        term: str = "",
        metric_id: str = "",
        observed: Experience | None = None,
        keep_sql: bool = False,
    ) -> Experience:
        if kind not in ("like", "correction"):
            raise ValueError("反馈类型须为 like 或 correction。")
        question, note = question.strip(), note.strip()
        safe = _validate(question, sql, note)
        if term or metric_id:
            if kind != "correction":
                raise ValueError("团队叫法必须由纠偏操作明确确认。")
            validate_term(question, term, metric_id)
        intent = _intent(question)
        if not intent:
            raise GuardViolation("intent", "empty_memory", "请先提供明确的业务问题。")
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # The read and write share the same lock. A stale browser tab cannot
            # recreate a deleted entry or restore old SQL by changing only a note.
            current = db.execute(
                f"SELECT {_PUBLIC} FROM agent_memories WHERE intent = ?", (intent,)
            ).fetchone()
            if observed is not None:
                if not current or current["id"] != observed.id:
                    raise ValueError("该条记忆已删除或替换，请重新问数。")
                if current["sql"] != observed.sql:
                    if kind == "like":
                        return _experience(current)
                    if current["sql"] != safe:
                        raise ValueError("该条记忆的 SQL 已变更，请重新问数后再纠偏。")
            if keep_sql and kind == "correction" and current and current["sql"] != safe:
                raise ValueError("已有不同的纠偏 SQL，请重新问数后再补充说明。")
            if (
                term
                and db.execute(
                    "SELECT 1 FROM agent_memories WHERE term<>'' AND intent<>? AND (instr(?,term)>0 OR instr(term,?)>0)",
                    (intent, term, term),
                ).fetchone()
            ):
                raise ValueError("团队叫法与已有记忆重叠，请先核对或移除旧记录。")
            # A note-only correction or a late feedback form cannot silently
            # remove a binding added while the old question was open.
            if not term and kind == "correction" and current and current["term"]:
                if safe != current["sql"]:
                    raise ValueError("请先移除已有团队绑定，再使用自定义 SQL。")
                term, metric_id = current["term"], current["metric_id"]
            # One atomic upsert resolves concurrent corrections and late likes.
            db.execute(
                """
                INSERT INTO agent_memories
                    (id, intent, question, sql, note, kind, created_at, updated_at, term, metric_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(intent) DO UPDATE SET
                    question = excluded.question, sql = excluded.sql, note = excluded.note,
                    kind = excluded.kind, updated_at = excluded.updated_at,
                    term = excluded.term, metric_id = excluded.metric_id
                WHERE (excluded.kind = 'correction' OR agent_memories.kind = 'like')
                  AND (agent_memories.kind <> excluded.kind OR agent_memories.sql <> excluded.sql
                       OR agent_memories.note <> excluded.note OR agent_memories.term <> excluded.term
                       OR agent_memories.metric_id <> excluded.metric_id)
                """,
                (uuid4().hex, intent, question, safe, note, kind, now, now, term, metric_id),
            )
            row = db.execute(
                f"SELECT {_PUBLIC} FROM agent_memories WHERE intent = ?", (intent,)
            ).fetchone()
            return _experience(row)

    def annotate_binding(self, item: Experience, note: str | None) -> Experience:
        """A later query can update the original note without creating a second rule."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                f"SELECT {_PUBLIC} FROM agent_memories WHERE id=? AND term=? AND metric_id=? AND term<>''",
                (item.id, item.term, item.metric_id),
            ).fetchone()
            if not row:
                raise ValueError("叫法已删除或变更，请重新问数。")
            saved = _experience(row)
            if note is not None:
                note = note.strip()
                _validate(saved.question, saved.sql, note)
                if note != saved.note:
                    db.execute(
                        "UPDATE agent_memories SET note=?,updated_at=? WHERE id=?",
                        (note, datetime.now(timezone.utc).isoformat(), saved.id),
                    )
                    saved.note = note
            return saved

    def list_all(self) -> list[Experience]:
        """Most recently updated examples, bounded so the UI cannot dump unlimited data."""
        with closing(self._connect()) as db:
            rows = db.execute(
                f"SELECT {_PUBLIC} FROM agent_memories ORDER BY updated_at DESC, id LIMIT ?",
                (_RECENT_LIMIT,),
            ).fetchall()
        result = []
        for row in rows:
            try:
                result.append(_experience(row))
            except ValueError:
                continue
        return result

    def delete(self, id: str) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM agent_memories WHERE id = ?", (id,)).rowcount == 1

    def search(self, question: str, k: int = 3) -> list[Experience]:
        """Score only questions. Free-text notes cannot promote their own examples."""
        if k < 1 or not question.strip():
            return []
        check_prompt(question)
        intent = _intent(question)
        if not intent:
            return []
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            keys = db.execute(
                "SELECT intent FROM agent_memories ORDER BY updated_at DESC, id LIMIT ?",
                (_RECENT_LIMIT,),
            ).fetchall()
            corpus = {row["intent"]: row["intent"] for row in keys}
            # Always look up a reviewed match, even if it predates the recency window.
            if db.execute("SELECT 1 FROM agent_memories WHERE intent = ?", (intent,)).fetchone():
                corpus[intent] = intent
            terms = db.execute(
                "SELECT intent FROM agent_memories WHERE term<>'' AND instr(?,term)>0 ORDER BY intent LIMIT 2",
                (question,),
            ).fetchall()
            for item in terms:
                corpus[item["intent"]] = item["intent"]
            hits = HybridIndex(corpus).search(intent, k=len(corpus))
            scores = {}
            for hit in hits:
                if hit.cosine >= 0.2:
                    # Two lists, each with best possible reciprocal rank 1/(60+1).
                    rrf = min(1.0, hit.score * 61 / 2)
                    scores[hit.key] = min(0.999, round(0.8 * hit.cosine + 0.2 * rrf, 4))
            for item in terms:
                # Exact matches on approved terminology outrank merely similar questions.
                key = item["intent"]
                scores[key] = max(0.99, scores.get(key, 0))
            if intent in corpus:
                scores[intent] = 1.0
            result = []
            mandatory = {item["intent"] for item in terms}
            ranked = sorted(scores, key=lambda key: (key not in mandatory, -scores[key], key))
            for key in ranked[: min(k, _MAX_RESULTS)]:
                row = db.execute(
                    f"SELECT {_PUBLIC} FROM agent_memories WHERE intent = ?", (key,)
                ).fetchone()
                try:
                    result.append(_experience(row, scores[key]))
                except ValueError:
                    continue
            return result
