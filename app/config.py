"""Runtime settings, read once from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _bool(name: str, default: bool) -> bool:
    return _env(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_path: str = "data/jobs.db"
    job_cost: int = 40
    demo_user_credits: int = 1000

    # Slow upstream calls (LLM, TTS) run in their own thread pool so they can't
    # starve the default pool that serves short requests. Set to False to compare.
    capacity_isolation: bool = True
    upstream_threads: int = 16

    # Admission control: at most N syntheses in flight; wait briefly, then 429.
    max_concurrent_synthesis: int = 8
    synthesis_wait_seconds: float = 5.0

    # Jobs still "running" after this long are treated as interrupted on startup.
    stale_job_seconds: int = 600

    # Fake TTS provider.
    tts_latency_seconds: float = 1.0
    tts_failure_rate: float = 0.0

    # Segmentation model: "fake" (deterministic, no network) or "openai"
    # (any OpenAI-compatible Chat Completions endpoint).
    llm_provider: str = "fake"
    fake_llm_behavior: str = "good"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        return cls(
            database_path=_env("DATABASE_PATH", d.database_path),
            job_cost=int(_env("JOB_COST", str(d.job_cost))),
            demo_user_credits=int(_env("DEMO_USER_CREDITS", str(d.demo_user_credits))),
            capacity_isolation=_bool("CAPACITY_ISOLATION", d.capacity_isolation),
            upstream_threads=int(_env("UPSTREAM_THREADS", str(d.upstream_threads))),
            max_concurrent_synthesis=int(
                _env("MAX_CONCURRENT_SYNTHESIS", str(d.max_concurrent_synthesis))
            ),
            synthesis_wait_seconds=float(
                _env("SYNTHESIS_WAIT_SECONDS", str(d.synthesis_wait_seconds))
            ),
            stale_job_seconds=int(_env("STALE_JOB_SECONDS", str(d.stale_job_seconds))),
            tts_latency_seconds=float(_env("TTS_LATENCY_SECONDS", str(d.tts_latency_seconds))),
            tts_failure_rate=float(_env("TTS_FAILURE_RATE", str(d.tts_failure_rate))),
            llm_provider=_env("LLM_PROVIDER", d.llm_provider),
            fake_llm_behavior=_env("FAKE_LLM_BEHAVIOR", d.fake_llm_behavior),
            llm_base_url=_env("LLM_BASE_URL", d.llm_base_url),
            llm_api_key=_env("LLM_API_KEY", d.llm_api_key),
            llm_model=_env("LLM_MODEL", d.llm_model),
            llm_timeout_seconds=float(_env("LLM_TIMEOUT_SECONDS", str(d.llm_timeout_seconds))),
        )
