# 0001 SQLite in WAL mode first

**Status:** accepted

## Context

The production apps behind this repo are small: one server, a few instances, modest write rates. Operating a database server (backups, upgrades, connection limits, monitoring) would cost more attention than the product currently justifies.

## Decision

Use SQLite with `journal_mode=WAL`, `synchronous=NORMAL` and a 15 s `busy_timeout`. One database file per deployment (per product instance in production).

## Consequences

- Readers don't block the writer and vice versa, but there is still **exactly one writer at a time**. Every write transaction must be short, which drives [0002](0002-network-calls-outside-transactions.md).
- `synchronous=NORMAL` in WAL mode keeps the database consistent after an application crash; a power loss can drop the last few commits.
- Migration triggers to watch: write-lock wait times, recovery-point objectives, or a need for more than one application node. Moving to PostgreSQL would mean revisiting every SQLite-specific statement (`BEGIN IMMEDIATE`, partial indexes are portable, `PRAGMA`s are not) and re-testing concurrent charging and refunds, not just changing the connection string.
