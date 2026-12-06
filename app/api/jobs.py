"""POST /jobs: segment text with a model, synthesize it, charge for it exactly once.

Order of operations, and why:

1. Replay check (read-only)    retries return the original job without waiting for a slot
2. Acquire a synthesis slot     busy -> 429 before anything is charged
3. Reserve credits + create job one short write transaction
4. Slow work (LLM + TTS)        outside any transaction, in the upstream thread pool
5. Settle or refund             one short write transaction; a refund happens at most once
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.domain import ledger
from app.providers.fake_tts import TTSError
from app.providers.llm import LLMError
from app.runtime import Runtime
from app.segmentation import IntegrityError, segment
from app.workers.capacity import run_upstream

router = APIRouter()
logger = logging.getLogger(__name__)

# Vendor and model failures are part of normal operation: refund and report them.
EXPECTED_FAILURES = (TTSError, LLMError, IntegrityError)

UserId = Annotated[int, Header(alias="X-User-Id", gt=0)]
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
]


class CreateJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20_000)
    max_segment_chars: int = Field(default=150, ge=50, le=500)


def _process(runtime: Runtime, body: CreateJob) -> dict[str, Any]:
    """Blocking work: model call, then the vendor call. Runs in the upstream pool."""
    segmentation = segment(body.text, runtime.grouping_model, max_chars=body.max_segment_chars)
    audio = runtime.tts.synthesize([s.text for s in segmentation.segments])
    return {"segmentation": segmentation.to_dict(), "audio": audio}


@router.post("/jobs", status_code=201)
async def create_job(
    body: CreateJob,
    request: Request,
    response: Response,
    user_id: UserId,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    runtime: Runtime = request.app.state.runtime
    payload = body.model_dump()

    existing = await anyio.to_thread.run_sync(
        ledger.find_existing, runtime.db, user_id, idempotency_key, payload
    )
    if existing is not None:
        response.status_code = 200
        return await _view(runtime, existing, user_id, replayed=True)

    async with runtime.slots.acquire():
        reservation = await anyio.to_thread.run_sync(
            ledger.reserve, runtime.db, user_id, idempotency_key, payload, runtime.settings.job_cost
        )
        if reservation.replayed:  # lost a race with an identical concurrent request
            response.status_code = 200
            return await _view(runtime, reservation.job_id, user_id, replayed=True)
        try:
            result = await run_upstream(_process, runtime, body, threads=runtime.upstream_threads)
        except Exception as exc:
            logger.warning("job %s failed: %s", reservation.job_id, type(exc).__name__)
            await anyio.to_thread.run_sync(
                ledger.fail_and_refund,
                runtime.db,
                reservation.job_id,
                "Processing failed; your credits were refunded. You can retry with a new key.",
            )
            if not isinstance(exc, EXPECTED_FAILURES):
                raise  # a bug: refund the user, but still surface a 500
        else:
            await anyio.to_thread.run_sync(ledger.settle, runtime.db, reservation.job_id, result)
    return await _view(runtime, reservation.job_id, user_id, replayed=False)


@router.get("/jobs/{job_id}")
async def get_job(job_id: int, request: Request, user_id: UserId) -> dict[str, Any]:
    return await _view(request.app.state.runtime, job_id, user_id, replayed=False)


async def _view(runtime: Runtime, job_id: int, user_id: int, *, replayed: bool) -> dict[str, Any]:
    job = await anyio.to_thread.run_sync(ledger.get_job, runtime.db, job_id, user_id)
    return {**job, "replayed": replayed}
