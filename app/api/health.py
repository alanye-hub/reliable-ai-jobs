from __future__ import annotations

from fastapi import APIRouter, Request

from app.db import read

router = APIRouter()


@router.get("/health")
def health(request: Request) -> dict[str, str]:
    """A short, synchronous endpoint, like login or a catalog lookup. FastAPI runs it
    on the default thread pool, which is exactly what slow upstream calls must not
    exhaust."""
    with read(request.app.state.runtime.db) as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok"}
