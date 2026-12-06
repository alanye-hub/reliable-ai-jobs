"""Measure /health latency while many slow jobs run, with and without capacity isolation.

    python scripts/load_demo.py --jobs 60 --tts-latency 3

Starts the real server (uvicorn) twice on a temporary database, once per mode,
fires the jobs concurrently, and sends a /health probe every 100 ms while they run.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def free_port() -> int:
    # Let the OS pick a free port, so another local server on a fixed port can't
    # answer the demo's requests by mistake.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_ready(base: str, server: subprocess.Popen) -> None:
    async with httpx.AsyncClient() as client:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError(f"demo server exited early (code {server.returncode})")
            try:
                if (await client.get(f"{base}/health")).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            await asyncio.sleep(0.1)
    raise RuntimeError("server did not start")


async def run_mode(isolation: bool, args: argparse.Namespace) -> dict:
    port = free_port()
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            **os.environ,
            "DATABASE_PATH": str(Path(tmp) / "demo.db"),
            "DEMO_USER_CREDITS": str(40 * args.jobs),
            "CAPACITY_ISOLATION": "true" if isolation else "false",
            "UPSTREAM_THREADS": str(args.upstream_threads),
            "MAX_CONCURRENT_SYNTHESIS": str(args.jobs + 10),
            "SYNTHESIS_WAIT_SECONDS": "60",
            "TTS_LATENCY_SECONDS": str(args.tts_latency),
        }
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=env,
        )  # fmt: skip
        base = f"http://127.0.0.1:{port}"
        try:
            await wait_ready(base, server)
            limits = httpx.Limits(max_connections=args.jobs + 20)
            async with httpx.AsyncClient(timeout=300, limits=limits) as client:
                latencies: list[float] = []
                done = asyncio.Event()

                async def submit(n: int) -> int:
                    r = await client.post(
                        f"{base}/jobs",
                        json={"text": f"Demo job number {n}. It takes a while."},
                        headers={"X-User-Id": "1", "Idempotency-Key": f"demo-{n:06d}"},
                    )
                    return r.status_code

                async def probe_once() -> None:
                    started = time.perf_counter()
                    await client.get(f"{base}/health")
                    latencies.append((time.perf_counter() - started) * 1000)

                async def probe() -> None:
                    # Fire a probe every 100 ms without waiting for the previous one, so a
                    # stalled period produces many slow samples, not just one.
                    probes = []
                    while not done.is_set():
                        probes.append(asyncio.create_task(probe_once()))
                        await asyncio.sleep(0.1)
                    await asyncio.gather(*probes)

                prober = asyncio.create_task(probe())
                started = time.perf_counter()
                codes = await asyncio.gather(*(submit(n) for n in range(args.jobs)))
                elapsed = time.perf_counter() - started
                done.set()
                await prober
                resp = await client.get(f"{base}/users/1")
                resp.raise_for_status()
                account = resp.json()
        finally:
            server.terminate()
            server.wait(timeout=10)
    return {
        "mode": "isolated pool" if isolation else "shared default pool",
        "jobs_ok": sum(c == 201 for c in codes),
        "elapsed_s": elapsed,
        "p50": statistics.median(latencies),
        "p95": percentile(latencies, 95),
        "max": max(latencies),
        "ledger_ok": account["credits"] == account["ledger_total"],
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=60)
    parser.add_argument("--tts-latency", type=float, default=3.0)
    parser.add_argument("--upstream-threads", type=int, default=16)
    args = parser.parse_args()

    rows = [await run_mode(False, args), await run_mode(True, args)]
    print(
        f"\n{args.jobs} concurrent jobs, fake TTS latency {args.tts_latency}s, "
        f"upstream pool {args.upstream_threads} threads, default pool 40 threads\n"
    )
    print("| Mode | Jobs OK | Wall time | /health p50 | /health p95 | /health max | Ledger |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(
            f"| {r['mode']} | {r['jobs_ok']}/{args.jobs} | {r['elapsed_s']:.1f} s "
            f"| {r['p50']:.0f} ms | {r['p95']:.0f} ms | {r['max']:.0f} ms "
            f"| {'balanced' if r['ledger_ok'] else 'MISMATCH'} |"
        )


if __name__ == "__main__":
    asyncio.run(main())
