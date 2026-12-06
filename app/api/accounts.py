"""Demo-only account endpoints. Real auth is out of scope: callers pass X-User-Id."""

from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.domain import ledger

router = APIRouter()


class CreateUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credits: int = Field(default=1000, ge=0, le=1_000_000)


@router.post("/users", status_code=201)
async def create_user(body: CreateUser, request: Request) -> dict[str, Any]:
    db = request.app.state.runtime.db
    user_id = await anyio.to_thread.run_sync(ledger.create_user, db, body.credits)
    return await anyio.to_thread.run_sync(ledger.get_account, db, user_id)


@router.get("/users/{user_id}")
async def get_account(user_id: int, request: Request) -> dict[str, Any]:
    return await anyio.to_thread.run_sync(ledger.get_account, request.app.state.runtime.db, user_id)
