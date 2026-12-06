"""Credits, jobs and the ledger.

The rules this module enforces:

* One idempotency key = one job = at most one charge, even under concurrent retries.
* The same key with a different request body is rejected, never silently reused.
* Credits are reserved *before* the slow call, in a short transaction.
* A failed job is refunded exactly once, to the user it was charged to.
* Every balance change has a ledger row, so balance == sum(ledger) for each user.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import read, transaction, utc_now


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class UserNotFound(DomainError):
    status_code, code = 404, "user_not_found"


class JobNotFound(DomainError):
    status_code, code = 404, "job_not_found"


class InsufficientCredits(DomainError):
    status_code, code = 402, "insufficient_credits"


class IdempotencyConflict(DomainError):
    status_code, code = 409, "idempotency_key_reused"


@dataclass(frozen=True)
class Reservation:
    job_id: int
    replayed: bool


def request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def create_user(db: str, credits: int) -> int:
    now = utc_now()
    with transaction(db) as conn:
        user_id = conn.execute(
            "INSERT INTO users (credits, created_at) VALUES (?, ?)", (credits, now)
        ).lastrowid
        if credits:
            conn.execute(
                "INSERT INTO ledger (user_id, change, reason, created_at)"
                " VALUES (?, ?, 'grant', ?)",
                (user_id, credits, now),
            )
    return int(user_id)


def find_existing(db: str, user_id: int, key: str, payload: dict[str, Any]) -> int | None:
    """Cheap pre-check so retries don't queue for a synthesis slot. Not authoritative:
    `reserve` repeats the check inside its write transaction."""
    with read(db) as conn:
        row = conn.execute(
            "SELECT id, request_hash FROM jobs WHERE user_id = ? AND idempotency_key = ?",
            (user_id, key),
        ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != request_hash(payload):
        raise IdempotencyConflict("This Idempotency-Key was already used with a different body.")
    return int(row["id"])


def reserve(db: str, user_id: int, key: str, payload: dict[str, Any], cost: int) -> Reservation:
    """Create the job and take the credits in one short write transaction."""
    digest = request_hash(payload)
    now = utc_now()
    with transaction(db) as conn:
        existing = conn.execute(
            "SELECT id, request_hash FROM jobs WHERE user_id = ? AND idempotency_key = ?",
            (user_id, key),
        ).fetchone()
        if existing is not None:
            if existing["request_hash"] != digest:
                raise IdempotencyConflict(
                    "This Idempotency-Key was already used with a different body."
                )
            return Reservation(int(existing["id"]), replayed=True)

        if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
            raise UserNotFound(f"User {user_id} does not exist.")
        # Conditional update: the balance check and the deduction are one statement.
        charged = conn.execute(
            "UPDATE users SET credits = credits - ? WHERE id = ? AND credits >= ?",
            (cost, user_id, cost),
        ).rowcount
        if not charged:
            raise InsufficientCredits(f"This job costs {cost} credits.")

        job_id = conn.execute(
            """
            INSERT INTO jobs (user_id, idempotency_key, request_hash, status, cost,
                              input_json, created_at, updated_at)
            VALUES (?, ?, ?, 'running', ?, ?, ?, ?)
            """,
            (user_id, key, digest, cost, json.dumps(payload, ensure_ascii=False), now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO ledger (user_id, job_id, change, reason, created_at)"
            " VALUES (?, ?, ?, 'reserve', ?)",
            (user_id, job_id, -cost, now),
        )
    return Reservation(int(job_id), replayed=False)


def settle(db: str, job_id: int, result: dict[str, Any]) -> bool:
    """Mark a running job as succeeded. Returns False if it was no longer running
    (for example, the recovery sweep already failed and refunded it)."""
    with transaction(db) as conn:
        changed = conn.execute(
            "UPDATE jobs SET status = 'succeeded', result_json = ?, updated_at = ?"
            " WHERE id = ? AND status = 'running'",
            (json.dumps(result, ensure_ascii=False), utc_now(), job_id),
        ).rowcount
    return bool(changed)


def fail_and_refund(db: str, job_id: int, error: str) -> bool:
    """Fail a running job and return its credits. Safe to call any number of times,
    from any number of threads: only the first call changes anything."""
    now = utc_now()
    with transaction(db) as conn:
        job = conn.execute("SELECT user_id, cost FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise JobNotFound(f"Job {job_id} does not exist.")
        changed = conn.execute(
            "UPDATE jobs SET status = 'failed', refunded = 1, error = ?, updated_at = ?"
            " WHERE id = ? AND status = 'running' AND refunded = 0",
            (error, now, job_id),
        ).rowcount
        if not changed:
            return False
        conn.execute(
            "UPDATE users SET credits = credits + ? WHERE id = ?", (job["cost"], job["user_id"])
        )
        conn.execute(
            "INSERT INTO ledger (user_id, job_id, change, reason, created_at)"
            " VALUES (?, ?, ?, 'refund', ?)",
            (job["user_id"], job_id, job["cost"], now),
        )
    return True


def recover_stale_jobs(db: str, older_than_seconds: int) -> list[int]:
    """Jobs left 'running' by a crash or restart would hold the user's credits forever.
    On startup, fail and refund any that have not been touched for a while."""
    cutoff = (datetime.now(UTC) - timedelta(seconds=older_than_seconds)).isoformat(
        timespec="milliseconds"
    )
    with read(db) as conn:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE status = 'running' AND updated_at < ?", (cutoff,)
        ).fetchall()
    return [
        row["id"]
        for row in rows
        if fail_and_refund(db, row["id"], "Interrupted before completion; credits refunded.")
    ]


def get_job(db: str, job_id: int, user_id: int) -> dict[str, Any]:
    with read(db) as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE id = ? AND user_id = ?", (job_id, user_id)
        ).fetchone()
    if row is None:
        raise JobNotFound(f"Job {job_id} does not exist.")
    return {
        "id": row["id"],
        "status": row["status"],
        "cost": row["cost"],
        "refunded": bool(row["refunded"]),
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_account(db: str, user_id: int, limit: int = 50) -> dict[str, Any]:
    with read(db) as conn:
        user = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            raise UserNotFound(f"User {user_id} does not exist.")
        total = conn.execute(
            "SELECT COALESCE(SUM(change), 0) AS total FROM ledger WHERE user_id = ?", (user_id,)
        ).fetchone()["total"]
        entries = conn.execute(
            "SELECT job_id, change, reason, created_at FROM ledger WHERE user_id = ?"
            " ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return {
        "user_id": user_id,
        "credits": user["credits"],
        "ledger_total": total,
        "ledger": [dict(e) for e in entries],
    }
