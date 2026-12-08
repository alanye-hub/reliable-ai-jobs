# reliable-ai-jobs

English | [简体中文](README.zh-CN.md)

[![CI](https://github.com/alanye-hub/reliable-ai-jobs/actions/workflows/ci.yml/badge.svg)](https://github.com/alanye-hub/reliable-ai-jobs/actions/workflows/ci.yml)

A FastAPI reference service for running slow, billable AI jobs **without double charging**, **without slow calls freezing the API**, and **without letting an LLM change the user's text**.

## Why this exists

I build and operate three WeChat Mini Programs (AI voiceover and video transcript extraction). Their backends call slow, flaky, paid vendors. Users double-tap on bad mobile networks, clients retry, vendors time out, and processes get restarted mid-job.

This repo re-implements the patterns I use in those backends, generically and with fake vendors, so the design can be read, run and tested in a few minutes. The production code stays private because it contains vendor integrations and user data.

## Quick start

```bash
docker compose up --build        # or: make dev
```

A demo user (id `1`, 1000 credits) is created on first start. Each job costs 40 credits.

```bash
# Submit a job. Run it twice: the second call returns the same job, and you're charged once.
curl -s localhost:8000/jobs -H 'X-User-Id: 1' -H 'Idempotency-Key: demo-0001' \
  -H 'Content-Type: application/json' \
  -d '{"text": "The storm hit at dawn. By noon the harbor was empty."}'

# Force a vendor failure: the job fails and the credits come back, once.
curl -s localhost:8000/jobs -H 'X-User-Id: 1' -H 'Idempotency-Key: demo-0002' \
  -H 'Content-Type: application/json' -d '{"text": "This one fails [tts-fail]."}'

# Balance and ledger. credits always equals ledger_total.
curl -s localhost:8000/users/1
```

## How a job flows

```mermaid
sequenceDiagram
    participant C as Client
    participant API as FastAPI
    participant DB as SQLite (WAL)
    participant UP as Upstream pool
    C->>API: POST /jobs (Idempotency-Key)
    API->>DB: replay check (read-only)
    API->>API: acquire synthesis slot (busy: 429, nothing charged)
    API->>DB: BEGIN IMMEDIATE: re-check key, deduct credits, insert job + ledger row, COMMIT
    API->>UP: segment text (LLM) + synthesize (TTS), no transaction open
    alt success
        API->>DB: mark succeeded (only if still running)
    else failure
        API->>DB: mark failed + refund (only if not refunded yet)
    end
    API-->>C: job
```

More detail: [docs/architecture.md](docs/architecture.md).

## Failure scenarios

| Scenario | What happens | Test |
|---|---|---|
| Client retries with the same key | Same job returned (`200`, `replayed: true`), charged once | `test_idempotency.py::test_same_key_charges_once_and_returns_the_same_job` |
| 10 identical requests arrive at once | One job, one charge; nine replays | `test_idempotency.py::test_concurrent_retries_with_one_key_charge_once` |
| Same key, different body | `409`, nothing charged | `test_idempotency.py::test_same_key_with_a_different_body_is_rejected` |
| Vendor fails | Job `failed`, credits refunded, ledger shows reserve + refund | `test_refunds.py::test_upstream_failure_refunds_the_user` |
| Refund triggered from 16 threads | Exactly one refund | `test_refunds.py::test_refund_happens_exactly_once_under_concurrency` |
| Late success after a refund | Ignored; the job stays failed | `test_refunds.py::test_settle_after_refund_is_ignored` |
| Process killed mid-job | Next startup fails and refunds it, once | `test_refunds.py::test_startup_recovers_jobs_interrupted_by_a_crash` |
| Unexpected bug in processing | User refunded, error still surfaces as `500` | `test_refunds.py::test_unexpected_bug_still_refunds_but_returns_500` |
| All synthesis slots busy | `429` with `Retry-After`, nothing charged | `test_capacity.py::test_full_service_returns_429_without_charging` |
| Slow jobs saturate threads | `/health` stays fast with the isolated pool | `test_capacity.py` |
| Model drops, duplicates or reorders ids, returns junk, or errors | Batch falls back to sentence rules; text unchanged | `test_segmentation.py` |

Run them: `make test` (65 tests, about 6 s).

## Keeping the model away from the text

Splitting long text for text-to-speech needs semantic judgment, but an LLM asked to "split this text" can drop, repeat or rewrite words. Here the model never returns text:

1. Code splits the text into numbered units (sentences, with Chinese and English punctuation rules).
2. The model returns only groups of unit ids: `{"segments": [{"unit_ids": [1, 2]}, {"unit_ids": [3]}]}`.
3. Code accepts the grouping only if it covers every id exactly once, in order, within the length limit. Otherwise that batch falls back to deterministic sentence-boundary grouping.
4. A final check confirms the joined segments equal the source, character for character.

The model decides *where* to break. Code guarantees *what* comes out. See [ADR 0004](docs/decisions/0004-llm-returns-ids-not-text.md).

Set `LLM_PROVIDER=openai` with `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` to use any OpenAI-compatible endpoint. The default is a deterministic fake model with switchable failure modes (`FAKE_LLM_BEHAVIOR=drop|reorder|overlong|error|garbage`).

## Measured: slow calls vs. short requests

`make demo` starts the real server twice and sends 60 concurrent jobs (fake TTS blocks a thread for 3 s), while probing `/health` every 100 ms:

| Mode | Jobs OK | Wall time | /health p50 | /health p95 | /health max | Ledger |
|---|---|---|---|---|---|---|
| shared default pool | 60/60 | 6.2 s | 74 ms | 2748 ms | 3007 ms | balanced |
| isolated pool | 60/60 | 12.2 s | 4 ms | 12 ms | 75 ms | balanced |

Measured on a 2-vCPU Linux container (Python 3.13). Your numbers will differ; rerun `make demo` to check.

The trade-off is visible: the isolated pool (16 threads) finishes the batch later than the 40-thread default pool, but short requests never wait. Throughput for slow work becomes an explicit setting (`UPSTREAM_THREADS`) instead of an accident.

## Design decisions

- [0001 SQLite in WAL mode first](docs/decisions/0001-sqlite-wal-first.md)
- [0002 No network calls inside write transactions](docs/decisions/0002-network-calls-outside-transactions.md)
- [0003 A separate thread pool for slow upstream calls](docs/decisions/0003-capacity-pools-for-slow-calls.md)
- [0004 The LLM returns ids, not text](docs/decisions/0004-llm-returns-ids-not-text.md)

## Limits, and what I'd change at scale

- **One writer.** SQLite serializes writes. Transactions here are a few milliseconds, which is fine at this scale. When lock waits, recovery targets or multiple nodes make it a constraint, I'd move to PostgreSQL, and treat that as a concurrency migration (row locks, `SELECT ... FOR UPDATE` or conditional updates, retry on serialization failure), not a connection-string change.
- **Per-process limits.** Slots and thread pools are in-process. With several worker processes, each has its own; a global cap would need a shared counter (for example in Redis or the database).
- **Synchronous jobs.** The request waits for the job. For longer work I'd return `202` and let workers pull jobs with leases and heartbeats.
- **Local guarantees only.** "Charged once" covers this service's ledger. It can't stop a vendor from billing a retried request; that needs vendor-side idempotency keys where available.
- **Demo auth.** `X-User-Id` stands in for real authentication.

## Project layout

```
app/
  api/            jobs, accounts (demo), health
  domain/ledger.py   reserve / settle / fail_and_refund / recover_stale_jobs
  workers/        capacity.py (upstream pool), slots.py (admission control)
  segmentation/   units, validate, fallback, segment()
  providers/      fake TTS, fake + OpenAI-compatible grouping model
  db.py           SQLite WAL, schema, short transactions
tests/            65 tests: idempotency, refunds, capacity, segmentation
scripts/load_demo.py
docs/             architecture and decision records
```

## Background

Built by Alan Ye, a senior Python backend engineer. The ledger, idempotency, capacity-pool and segmentation patterns come from my production Mini Program backends and my AI content workbench. The startup recovery sweep and the partial unique indexes on the ledger were added in this reference version.

MIT licensed.
