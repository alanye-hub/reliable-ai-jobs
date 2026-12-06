"""Separate thread capacity for slow, blocking upstream calls.

FastAPI/Starlette run every sync endpoint and dependency on AnyIO's default thread
limiter (40 threads). If 40 slow TTS or LLM calls occupy those threads, a 5 ms login
or health check queues behind them and the whole service looks frozen.

`run_upstream` sends slow calls to their own limiter instead. Limiters are stored per
event loop (RunVar), the same way AnyIO stores its default one, so separate test
clients never share state.

This is in-process isolation: one process, one pool per event loop. It does not
protect against CPU saturation, and with several worker processes each one has its
own pool.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TypeVar

import anyio
from anyio.lowlevel import RunVar

T = TypeVar("T")

_upstream: RunVar[anyio.CapacityLimiter] = RunVar("upstream_limiter")


def _upstream_limiter(threads: int) -> anyio.CapacityLimiter:
    try:
        return _upstream.get()
    except LookupError:
        limiter = anyio.CapacityLimiter(max(1, threads))
        _upstream.set(limiter)
        return limiter


async def run_upstream(func: Callable[..., T], *args: object, threads: int | None) -> T:
    """Run a blocking upstream call. `threads=None` deliberately uses the default
    pool, which is only useful for demonstrating the problem this module solves."""
    limiter = _upstream_limiter(threads) if threads else None
    return await anyio.to_thread.run_sync(partial(func, *args), limiter=limiter)
