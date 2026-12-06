# Architecture

## Components

```mermaid
flowchart LR
    C[Client] -->|HTTP| API[FastAPI app]
    API -->|short reads/writes<br/>default thread pool| DB[(SQLite, WAL)]
    API -->|admission| S[Synthesis slots<br/>anyio.Semaphore]
    API -->|slow blocking calls<br/>upstream thread pool| W[_process]
    W --> SEG[segment]
    SEG --> M[Grouping model<br/>fake or OpenAI-compatible]
    W --> T[TTS vendor<br/>fake]
```

## Data model

| Table | Purpose | Key constraints |
|---|---|---|
| `users` | Current credit balance | `CHECK (credits >= 0)` |
| `jobs` | One row per accepted request | `UNIQUE (user_id, idempotency_key)`; `status IN (running, succeeded, failed)`; `refunded` flag |
| `ledger` | Every balance change | partial unique indexes: one `reserve` and one `refund` per job |

Invariant, checked in tests and in the demo: for every user, `users.credits == SUM(ledger.change)`.

## Job states

```mermaid
stateDiagram-v2
    [*] --> running: reserve (credits deducted)
    running --> succeeded: settle
    running --> failed: fail_and_refund (credits returned once)
    running --> failed: startup recovery (stale)
```

`settle` and `fail_and_refund` are both conditional updates on `status = 'running'`, so whichever runs first wins and the other becomes a no-op. A late success after a timeout refund cannot resurrect the job or double-count credits.

## Concurrency

- **Writes** use `BEGIN IMMEDIATE`, which takes SQLite's write lock at the start. The idempotency re-check, balance deduction, job insert and ledger insert happen under that one lock.
- **Balance checks** are conditional updates (`UPDATE ... SET credits = credits - ? WHERE credits >= ?`), not read-then-write.
- **Slow work** runs with no transaction open, in a dedicated thread pool (`run_upstream`).
- **Admission control** (`SynthesisSlots`) runs before reservation, so a `429` never costs credits.
- **Replays** are answered from a read-only check before waiting for a slot. The write transaction repeats the check, so a race between two identical requests still produces one job.

## Configuration

All settings come from environment variables; see [.env.example](../.env.example).
