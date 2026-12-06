"""SQLite in WAL mode with short, explicit transactions.

WAL lets readers proceed while a writer commits, but SQLite still has exactly one
writer at a time. Every write path here therefore keeps its transaction short and
never waits on the network while holding the write lock.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    credits     INTEGER NOT NULL CHECK (credits >= 0),
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id               INTEGER PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(id),
    idempotency_key  TEXT NOT NULL,
    request_hash     TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    cost             INTEGER NOT NULL CHECK (cost >= 0),
    refunded         INTEGER NOT NULL DEFAULT 0,
    input_json       TEXT NOT NULL,
    result_json      TEXT,
    error            TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS jobs_running ON jobs (status, updated_at);

CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    job_id      INTEGER REFERENCES jobs(id),
    change      INTEGER NOT NULL,
    reason      TEXT NOT NULL CHECK (reason IN ('grant', 'reserve', 'refund')),
    created_at  TEXT NOT NULL
);
-- Belt and braces: even a buggy code path cannot charge or refund a job twice.
CREATE UNIQUE INDEX IF NOT EXISTS ledger_one_reserve_per_job
    ON ledger (job_id) WHERE reason = 'reserve';
CREATE UNIQUE INDEX IF NOT EXISTS ledger_one_refund_per_job
    ON ledger (job_id) WHERE reason = 'refund';
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: we issue BEGIN/COMMIT ourselves, so nothing is implicit.
    conn = sqlite3.connect(path, timeout=15, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


@contextmanager
def transaction(path: str | Path, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE takes the write lock up front, so a read-then-write inside
    the block cannot interleave with another writer."""
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


@contextmanager
def read(path: str | Path) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


def init_db(path: str | Path) -> None:
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
