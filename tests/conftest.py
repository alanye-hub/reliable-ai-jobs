from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_path=str(tmp_path / "test.db"),
        job_cost=40,
        demo_user_credits=1000,
        tts_latency_seconds=0.0,
        synthesis_wait_seconds=0.2,
    )


@pytest.fixture
def make_client() -> Callable[..., httpx.AsyncClient]:
    def build(settings: Settings, **overrides) -> httpx.AsyncClient:
        app = create_app(dataclasses.replace(settings, **overrides))
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        client.app = app  # type: ignore[attr-defined]
        return client

    return build


@pytest.fixture
async def client(settings, make_client) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(settings) as c:
        yield c


def headers(key: str, user_id: int = 1) -> dict[str, str]:
    return {"X-User-Id": str(user_id), "Idempotency-Key": key}
