# 0002 No network calls inside write transactions

**Status:** accepted

## Context

A TTS or LLM call takes seconds and sometimes tens of seconds. With SQLite's single writer, holding the write lock across that call would block every other user's charge, refund and signup for the same duration.

The obvious alternative, "call the vendor first, charge afterwards", lets a user get work they can't pay for, and makes duplicate submissions race.

## Decision

Split each job into three steps:

1. **Reserve**: one short transaction that checks the idempotency key, deducts credits with a conditional update, and writes the job and a `reserve` ledger row.
2. **Work**: the slow call, with no transaction open.
3. **Settle or refund**: one short transaction, conditional on the job still being `running`. Refunds also require `refunded = 0`.

## Consequences

- The write lock is held for milliseconds, independent of vendor latency.
- Between steps 1 and 3 the job is `running` and the credits are held. If the process dies there, nothing would release them, so startup runs a recovery sweep that fails and refunds stale `running` jobs.
- Refunds are idempotent in two layers: the conditional update, and a partial unique index allowing one `refund` ledger row per job.
- This guarantees consistency of *our* ledger. It cannot prevent the vendor from billing us for a call we then refund to the user.
