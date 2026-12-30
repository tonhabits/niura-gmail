"""SQLite (WAL) storage for queue metadata only.

Email content is never stored in the database: rows hold identifiers,
priority, status, timestamps and the SHA-256/size of the spooled payload.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    dedupe_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    priority INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'sent', 'failed', 'deferred')),
    payload_sha256 TEXT NOT NULL,
    payload_size INTEGER NOT NULL,
    spool_name TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL,
    sent_at REAL,
    transport TEXT,
    last_error TEXT,
    batch_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_due
    ON events (status, priority DESC, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_events_kind_status
    ON events (kind, status);
CREATE TABLE IF NOT EXISTS quota_usage (
    day TEXT PRIMARY KEY,
    used INTEGER NOT NULL DEFAULT 0,
    exhausted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS outbound_refs (
    message_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    thread_id TEXT,
    kind TEXT,
    created_at REAL NOT NULL,
    rfc_message_id TEXT,
    references_header TEXT
);
CREATE INDEX IF NOT EXISTS idx_outbound_thread ON outbound_refs (thread_id);
"""


def _chmod_quiet(path: Path, mode: int) -> None:
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def meta_get(db: "Database", key: str) -> Optional[str]:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None and row["value"] is not None else None


def meta_set(db: "Database", key: str, value: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._ensure()

    def _ensure(self) -> None:
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass
        conn = sqlite3.connect(str(self.path), timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
            for column, ddl in (
                ("thread_id", "ALTER TABLE events ADD COLUMN thread_id TEXT"),
                ("thread_key", "ALTER TABLE events ADD COLUMN thread_key TEXT"),
                ("draft", "ALTER TABLE events ADD COLUMN draft INTEGER NOT NULL DEFAULT 0"),
            ):
                if column not in cols:
                    conn.execute(ddl)
            ref_cols = {row[1] for row in conn.execute("PRAGMA table_info(outbound_refs)").fetchall()}
            for column, ddl in (
                ("rfc_message_id", "ALTER TABLE outbound_refs ADD COLUMN rfc_message_id TEXT"),
                ("references_header", "ALTER TABLE outbound_refs ADD COLUMN references_header TEXT"),
            ):
                if column not in ref_cols:
                    conn.execute(ddl)
            conn.commit()
        finally:
            conn.close()
        self._secure_files()

    def _secure_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            _chmod_quiet(Path(str(self.path) + suffix), 0o600)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            self._secure_files()
