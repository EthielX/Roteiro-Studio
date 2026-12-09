"""SQLite WAL repository with 100% parameterized queries."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.models import JobRecord, ScriptRecord, StyleExample, StyleProfile

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS style_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    client_name TEXT NOT NULL,
    niche_context TEXT NOT NULL,
    manual_markdown TEXT NOT NULL,
    default_cta TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS style_examples (
    id TEXT PRIMARY KEY,
    intent TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_style_examples_intent ON style_examples(intent);

CREATE TABLE IF NOT EXISTS scripts (
    id TEXT PRIMARY KEY,
    batch_date TEXT NOT NULL,
    sequence_num INTEGER NOT NULL,
    intent TEXT NOT NULL,
    title TEXT NOT NULL,
    hook_idea TEXT NOT NULL DEFAULT '',
    angle TEXT NOT NULL DEFAULT '',
    cta TEXT NOT NULL DEFAULT '',
    campaign TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    target_seconds INTEGER NOT NULL DEFAULT 45,
    word_count INTEGER NOT NULL,
    est_seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    qa_warnings_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    revision_count INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scripts_batch_date ON scripts(batch_date DESC, sequence_num ASC);
CREATE INDEX IF NOT EXISTS idx_scripts_status ON scripts(status);
CREATE INDEX IF NOT EXISTS idx_scripts_intent ON scripts(intent);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
"""


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Repository:
    """Thread-safe SQLite repository encapsulating all persistent storage."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            row = conn.execute("SELECT id FROM style_profile WHERE id = 1").fetchone()
            if not row:
                now = utc_now_iso()
                conn.execute(
                    "INSERT INTO style_profile (id, client_name, niche_context, manual_markdown, default_cta, updated_at) "
                    "VALUES (1, ?, ?, ?, ?, ?)",
                    (
                        "Sua Marca",
                        "Descreva o nicho, público-alvo e proposta de valor da marca.",
                        "",
                        "Chama no link da bio para saber mais!",
                        now,
                    ),
                )

    def ping(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return row is not None

    # --- Style Profile ---
    def get_style_profile(self) -> StyleProfile:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM style_profile WHERE id = 1").fetchone()
            return StyleProfile(
                id=row["id"],
                client_name=row["client_name"],
                niche_context=row["niche_context"],
                manual_markdown=row["manual_markdown"],
                default_cta=row["default_cta"],
                updated_at=row["updated_at"],
            )

    def update_style_profile(self, updates: dict[str, str]) -> StyleProfile:
        current = self.get_style_profile()
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE style_profile SET client_name=?, niche_context=?, manual_markdown=?, default_cta=?, updated_at=? WHERE id=1",
                (
                    updates.get("client_name", current.client_name),
                    updates.get("niche_context", current.niche_context),
                    updates.get("manual_markdown", current.manual_markdown),
                    updates.get("default_cta", current.default_cta),
                    now,
                ),
            )
        return self.get_style_profile()

    # --- Style Examples ---
    def create_example(self, *, intent: str, title: str, content: str, source_url: str = "") -> StyleExample:
        ex_id = f"ex_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO style_examples (id, intent, title, content, source_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (ex_id, intent, title, content, source_url, now),
            )
        return StyleExample(ex_id, intent, title, content, source_url, now)

    def list_examples(
        self,
        *,
        intent: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> tuple[list[StyleExample], int]:
        offset = (page - 1) * per_page
        where = "WHERE intent = ?" if intent else ""
        params: list[Any] = [intent] if intent else []
        with self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM style_examples {where}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM style_examples {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                [*params, per_page, offset],
            ).fetchall()
        items = [
            StyleExample(r["id"], r["intent"], r["title"], r["content"], r["source_url"], r["created_at"])
            for r in rows
        ]
        return items, int(total)

    def list_all_examples(self) -> list[StyleExample]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM style_examples ORDER BY created_at ASC").fetchall()
        return [
            StyleExample(r["id"], r["intent"], r["title"], r["content"], r["source_url"], r["created_at"])
            for r in rows
        ]

    def delete_example(self, example_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM style_examples WHERE id = ?", (example_id,))
            return cur.rowcount > 0

    # --- Scripts ---
    @staticmethod
    def _row_to_script(r: sqlite3.Row) -> ScriptRecord:
        warnings = tuple(json.loads(r["qa_warnings_json"] or "[]"))
        return ScriptRecord(
            id=r["id"],
            batch_date=r["batch_date"],
            sequence_num=r["sequence_num"],
            intent=r["intent"],
            title=r["title"],
            hook_idea=r["hook_idea"],
            angle=r["angle"],
            cta=r["cta"],
            campaign=r["campaign"],
            content=r["content"],
            target_seconds=r["target_seconds"],
            word_count=r["word_count"],
            est_seconds=r["est_seconds"],
            status=r["status"],
            qa_warnings=warnings,
            notes=r["notes"],
            revision_count=r["revision_count"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    def next_sequence_for_date(self, batch_date: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence_num), 0) AS mx FROM scripts WHERE batch_date = ?",
                (batch_date,),
            ).fetchone()
            return int(row["mx"]) + 1

    def count_scripts_for_date(self, batch_date: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM scripts WHERE batch_date = ?",
                (batch_date,),
            ).fetchone()
            return int(row["cnt"])

    def create_script(
        self,
        *,
        batch_date: str,
        sequence_num: int,
        intent: str,
        title: str,
        hook_idea: str,
        angle: str,
        cta: str,
        campaign: str,
        content: str,
        target_seconds: int,
        word_count: int,
        est_seconds: int,
        qa_warnings: tuple[str, ...],
        status: str = "draft",
        notes: str = "",
    ) -> ScriptRecord:
        script_id = f"scr_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scripts (
                    id, batch_date, sequence_num, intent, title, hook_idea, angle, cta, campaign,
                    content, target_seconds, word_count, est_seconds, status, qa_warnings_json,
                    notes, revision_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    script_id, batch_date, sequence_num, intent, title, hook_idea, angle, cta, campaign,
                    content, target_seconds, word_count, est_seconds, status,
                    json.dumps(list(qa_warnings), ensure_ascii=False), notes, now, now,
                ),
            )
            row = conn.execute("SELECT * FROM scripts WHERE id = ?", (script_id,)).fetchone()
        return self._row_to_script(row)

    def get_script(self, script_id: str) -> ScriptRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scripts WHERE id = ?", (script_id,)).fetchone()
        return self._row_to_script(row) if row else None

    def list_scripts(
        self,
        *,
        batch_date: str | None = None,
        status: str | None = None,
        intent: str | None = None,
        q: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> tuple[list[ScriptRecord], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if batch_date:
            clauses.append("batch_date = ?")
            params.append(batch_date)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if intent:
            clauses.append("intent = ?")
            params.append(intent)
        if q:
            clauses.append("(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(campaign) LIKE ?)")
            like = f"%{q.lower()}%"
            params.extend([like, like, like])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        offset = (page - 1) * per_page
        with self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM scripts {where}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM scripts {where} ORDER BY batch_date DESC, sequence_num ASC LIMIT ? OFFSET ?",
                [*params, per_page, offset],
            ).fetchall()
        return [self._row_to_script(r) for r in rows], int(total)

    def get_recent_topic_history(self, limit: int = 60) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT batch_date, intent, title, hook_idea FROM scripts ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"date": r["batch_date"], "intent": r["intent"], "title": r["title"], "hook_idea": r["hook_idea"]}
            for r in rows
        ]

    def update_script(
        self,
        script_id: str,
        *,
        title: str | None = None,
        intent: str | None = None,
        cta: str | None = None,
        content: str | None = None,
        target_seconds: int | None = None,
        word_count: int | None = None,
        est_seconds: int | None = None,
        qa_warnings: tuple[str, ...] | None = None,
        status: str | None = None,
        notes: str | None = None,
        increment_revision: bool = False,
    ) -> ScriptRecord | None:
        existing = self.get_script(script_id)
        if not existing:
            return None
        now = utc_now_iso()
        new_rev = existing.revision_count + 1 if increment_revision else existing.revision_count
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE scripts SET
                    title=?, intent=?, cta=?, content=?, target_seconds=?,
                    word_count=?, est_seconds=?, qa_warnings_json=?, status=?,
                    notes=?, revision_count=?, updated_at=?
                WHERE id=?
                """,
                (
                    title if title is not None else existing.title,
                    intent if intent is not None else existing.intent,
                    cta if cta is not None else existing.cta,
                    content if content is not None else existing.content,
                    target_seconds if target_seconds is not None else existing.target_seconds,
                    word_count if word_count is not None else existing.word_count,
                    est_seconds if est_seconds is not None else existing.est_seconds,
                    json.dumps(list(qa_warnings if qa_warnings is not None else existing.qa_warnings), ensure_ascii=False),
                    status if status is not None else existing.status,
                    notes if notes is not None else existing.notes,
                    new_rev,
                    now,
                    script_id,
                ),
            )
            row = conn.execute("SELECT * FROM scripts WHERE id = ?", (script_id,)).fetchone()
        return self._row_to_script(row)

    def delete_script(self, script_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM scripts WHERE id = ?", (script_id,))
            return cur.rowcount > 0

    def list_batches_summary(self, *, page: int = 1, per_page: int = 20) -> tuple[list[dict[str, Any]], int]:
        offset = (page - 1) * per_page
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(DISTINCT batch_date) FROM scripts").fetchone()[0]
            rows = conn.execute(
                """
                SELECT
                    batch_date,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END) AS draft,
                    SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END) AS approved,
                    SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) AS rejected,
                    SUM(CASE WHEN status = 'recorded' THEN 1 ELSE 0 END) AS recorded,
                    MAX(updated_at) AS last_updated_at
                FROM scripts
                GROUP BY batch_date
                ORDER BY batch_date DESC
                LIMIT ? OFFSET ?
                """,
                (per_page, offset),
            ).fetchall()
        items = [
            {
                "date": r["batch_date"],
                "total": int(r["total"]),
                "draft": int(r["draft"]),
                "approved": int(r["approved"]),
                "rejected": int(r["rejected"]),
                "recorded": int(r["recorded"]),
                "last_updated_at": r["last_updated_at"],
            }
            for r in rows
        ]
        return items, int(total)

    # --- Jobs ---
    @staticmethod
    def _row_to_job(r: sqlite3.Row) -> JobRecord:
        return JobRecord(
            id=r["id"],
            job_type=r["job_type"],
            status=r["status"],
            payload=json.loads(r["payload_json"]),
            result=json.loads(r["result_json"]) if r["result_json"] else None,
            error_message=r["error_message"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    def create_job(self, *, job_type: str, payload: dict[str, Any]) -> JobRecord:
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, job_type, status, payload_json, result_json, error_message, created_at, updated_at) "
                "VALUES (?, ?, 'queued', ?, NULL, NULL, ?, ?)",
                (job_id, job_type, json.dumps(payload, ensure_ascii=False), now, now),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_job(row)

    def update_job(
        self,
        job_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> JobRecord | None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status=?, result_json=?, error_message=?, updated_at=? WHERE id=?",
                (
                    status,
                    json.dumps(result, ensure_ascii=False) if result is not None else None,
                    error_message,
                    now,
                    job_id,
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def list_jobs(self, *, page: int = 1, per_page: int = 20) -> tuple[list[JobRecord], int]:
        offset = (page - 1) * per_page
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (per_page, offset),
            ).fetchall()
        return [self._row_to_job(r) for r in rows], int(total)
