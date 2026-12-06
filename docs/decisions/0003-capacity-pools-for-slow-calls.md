# 0003 A separate thread pool for slow upstream calls

**Status:** accepted

## Context

Vendor SDKs are mostly blocking. In FastAPI, blocking work runs on AnyIO's default thread limiter (40 threads), which also runs every sync endpoint and dependency: login, auth checks, catalog lookups. If a burst of slow vendor calls fills those threads, short requests queue behind them and the whole service looks frozen, even though nothing has failed.

## Decision

- Run slow upstream calls through `run_upstream`, which uses its own `anyio.CapacityLimiter` (`UPSTREAM_THREADS`, default 16), stored per event loop like AnyIO's default.
- Put admission control in front: at most `MAX_CONCURRENT_SYNTHESIS` jobs in flight; a request waits up to `SYNTHESIS_WAIT_SECONDS` for a slot, then gets `429` with `Retry-After`. The slot is acquired **before** credits are reserved.

## Consequences

- Measured with `make demo` (60 jobs, 3 s each): `/health` p95 dropped from about 2.7 s with the shared pool to about 12 ms with the isolated pool.
- Slow-work throughput is now an explicit setting. With 16 upstream threads the same batch takes about twice as long as with 40 shared threads. That is the intended trade-off: degrade slow work, not everything.
- This is per-process isolation. It does not address CPU saturation, and with several worker processes each one has its own pool and slot count.
- `429` rather than `503`: the service is healthy and nothing was charged; it is a capacity signal the client can retry.
