"""Admission control for synthesis.

Requests wait a short time for a slot. If none frees up, they get 429 *before*
any credits are reserved, so a busy service never charges for work it won't do.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio


class Busy(Exception):
    """All synthesis slots are taken. A capacity signal, not a server error."""


class SynthesisSlots:
    def __init__(self, size: int, wait_seconds: float):
        self.size = max(1, size)
        self.wait_seconds = max(0.0, wait_seconds)
        self._semaphore: anyio.Semaphore | None = None

    def _sem(self) -> anyio.Semaphore:
        # Created lazily inside the running event loop.
        if self._semaphore is None:
            self._semaphore = anyio.Semaphore(self.size)
        return self._semaphore

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        semaphore = self._sem()
        with anyio.move_on_after(self.wait_seconds) as scope:
            await semaphore.acquire()
        if scope.cancelled_caught:
            raise Busy
        try:
            yield
        finally:
            semaphore.release()
