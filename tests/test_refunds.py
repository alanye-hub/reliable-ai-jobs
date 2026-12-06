from __future__ import annotations

import threading
import time

import pytest

from app.domain import ledger
from app.providers.fake_tts import FAIL_MARKER
from tests.conftest import headers

pytestmark = pytest.mark.anyio


async def test_upstream_failure_refunds_the_user(client):
    response = await client.post(
        "/jobs", json={"text": f"This will fail {FAIL_MARKER}."}, headers=headers("fail-0000001")
    )

    job = response.json()
    assert response.status_code == 201
    assert job["status"] == "failed"
    assert job["refunded"] is True
    account = (await client.get("/users/1")).json()
    assert account["credits"] == 1000
    assert [e["reason"] for e in account["ledger"]] == ["refund", "reserve", "grant"]


async def test_retrying_a_failed_key_does_not_charge_again(client):
    body = {"text": f"Fails {FAIL_MARKER}."}
    await client.post("/jobs", json=body, headers=headers("fail-0000002"))
    replay = await client.post("/jobs", json=body, headers=headers("fail-0000002"))

    assert replay.json()["status"] == "failed"
    assert replay.json()["replayed"] is True
    assert (await client.get("/users/1")).json()["credits"] == 1000


async def test_insufficient_credits_creates_nothing(client):
    poor = (await client.post("/users", json={"credits": 10})).json()["user_id"]
    response = await client.post(
        "/jobs", json={"text": "Hello."}, headers=headers("poor-0000001", user_id=poor)
    )

    assert response.status_code == 402
    account = (await client.get(f"/users/{poor}")).json()
    assert account["credits"] == 10
    assert [e["reason"] for e in account["ledger"]] == ["grant"]


async def test_unexpected_bug_still_refunds_but_returns_500(settings, make_client):
    class BrokenTTS:
        def synthesize(self, segments):
            raise KeyError("bug")

    async with make_client(settings) as client:
        client.app.state.runtime.tts = BrokenTTS()
        with pytest.raises(KeyError):
            await client.post("/jobs", json={"text": "Hi."}, headers=headers("bug-00000001"))
        assert (await client.get("/users/1")).json()["credits"] == 1000


def test_refund_happens_exactly_once_under_concurrency(settings):
    from app.db import init_db

    init_db(settings.database_path)
    user = ledger.create_user(settings.database_path, 100)
    job = ledger.reserve(settings.database_path, user, "refund-once-1", {"text": "x"}, 40).job_id
    outcomes = []

    def worker():
        outcomes.append(ledger.fail_and_refund(settings.database_path, job, "failed"))

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert outcomes.count(True) == 1
    account = ledger.get_account(settings.database_path, user)
    assert account["credits"] == 100
    assert account["ledger_total"] == 100


def test_settle_after_refund_is_ignored(settings):
    from app.db import init_db

    init_db(settings.database_path)
    user = ledger.create_user(settings.database_path, 100)
    job = ledger.reserve(settings.database_path, user, "late-success-1", {"text": "x"}, 40).job_id

    assert ledger.fail_and_refund(settings.database_path, job, "timed out")
    assert ledger.settle(settings.database_path, job, {"late": True}) is False
    assert ledger.get_job(settings.database_path, job, user)["status"] == "failed"


def test_startup_recovers_jobs_interrupted_by_a_crash(settings, make_client):
    """A job left 'running' by a killed process is failed and refunded on the next
    start, once, and a second restart changes nothing."""
    from app.db import init_db

    init_db(settings.database_path)
    user = ledger.create_user(settings.database_path, 100)
    job = ledger.reserve(settings.database_path, user, "crashed-job-1", {"text": "x"}, 40).job_id
    time.sleep(0.05)

    make_client(settings, stale_job_seconds=0)  # "restart"
    make_client(settings, stale_job_seconds=0)  # and again

    assert ledger.get_job(settings.database_path, job, user)["status"] == "failed"
    account = ledger.get_account(settings.database_path, user)
    assert account["credits"] == 100
    assert [e["reason"] for e in account["ledger"]].count("refund") == 1
