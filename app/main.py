"""App factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import accounts, health, jobs
from app.config import Settings
from app.db import init_db, read
from app.domain import ledger
from app.runtime import Runtime
from app.workers.slots import Busy

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    init_db(settings.database_path)

    recovered = ledger.recover_stale_jobs(settings.database_path, settings.stale_job_seconds)
    if recovered:
        logger.warning("refunded %d interrupted job(s): %s", len(recovered), recovered)

    with read(settings.database_path) as conn:
        empty = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    if empty and settings.demo_user_credits:
        ledger.create_user(settings.database_path, settings.demo_user_credits)  # user 1

    app = FastAPI(title="reliable-ai-jobs", version="0.1.0")
    app.state.runtime = Runtime.build(settings)
    app.include_router(health.router)
    app.include_router(accounts.router)
    app.include_router(jobs.router)

    @app.exception_handler(ledger.DomainError)
    async def domain_error(_: Request, exc: ledger.DomainError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status_code
        )

    @app.exception_handler(Busy)
    async def busy(_: Request, __: Busy) -> JSONResponse:
        # 429, not 503: this is a capacity signal, and nothing was charged.
        return JSONResponse(
            {"error": {"code": "busy", "message": "All synthesis slots are busy; retry shortly."}},
            status_code=429,
            headers={"Retry-After": "10"},
        )

    return app
