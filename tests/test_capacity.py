"""Slow upstream calls must not starve short requests, and a full service must not charge."""

from __future__ import annotations

import time

import anyio
import pytest

from tests.conftest import headers

pytestmark = pytest.mark.anyio


async def _health_latency_while_busy(client, jobs: int) -> float:
    # Shrink the default pool so the effect shows up with a handful of requests.
    anyio.to_thread.current_default_thread_limiter().total_tokens = 4

    async with anyio.create_task_group() as tg:
        for n in range(jobs):
            tg.start_soon(_submit, client, n)
        await anyio.sleep(0.3)  # let the slow calls occupy their threads
        started = time.perf_counter()
        response = await client.get("/health")
        latency = time.perf_counter() - started
        assert response.status_code == 200
    return latency


async def _submit(client, n: int) -> None:
    await client.post("/jobs", json={"text": f"Job {n}."}, headers=headers(f"capacity-{n:04d}"))


async def test_isolated_pool_keeps_short_requests_fast(settings, make_client):
    async with make_client(
        settings,
        tts_latency_seconds=1.5,
        capacity_isolation=True,
        upstream_threads=8,
        max_concurrent_synthesis=50,
    ) as client:
        latency = await _health_latency_while_busy(client, jobs=8)
    assert latency < 0.5


async def test_shared_pool_makes_short_requests_wait(settings, make_client):
    async with make_client(
        settings,
        tts_latency_seconds=1.5,
        capacity_isolation=False,
        max_concurrent_synthesis=50,
    ) as client:
        latency = await _health_latency_while_busy(client, jobs=8)
    assert latency > 0.8


async def test_full_service_returns_429_without_charging(settings, make_client):
    async with make_client(
        settings, tts_latency_seconds=1.0, max_concurrent_synthesis=1, synthesis_wait_seconds=0.1
    ) as client:
        results = []

        async def submit(n):
            results.append(
                await client.post(
                    "/jobs", json={"text": f"Job {n}."}, headers=headers(f"busy-{n:06d}")
                )
            )

        async with anyio.create_task_group() as tg:
            tg.start_soon(submit, 1)
            await anyio.sleep(0.2)
            tg.start_soon(submit, 2)

        codes = sorted(r.status_code for r in results)
        assert codes == [201, 429]
        busy = next(r for r in results if r.status_code == 429)
        assert busy.headers["Retry-After"] == "10"
        assert (await client.get("/users/1")).json()["credits"] == 1000 - 40
