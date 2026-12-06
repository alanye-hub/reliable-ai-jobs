from __future__ import annotations

import anyio
import pytest

from app.domain import ledger
from tests.conftest import headers

pytestmark = pytest.mark.anyio

BODY = {"text": "First sentence. Second sentence.", "max_segment_chars": 150}


async def test_same_key_charges_once_and_returns_the_same_job(client):
    first = await client.post("/jobs", json=BODY, headers=headers("key-00000001"))
    second = await client.post("/jobs", json=BODY, headers=headers("key-00000001"))

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["replayed"] is True

    account = (await client.get("/users/1")).json()
    assert account["credits"] == 1000 - 40
    assert [e["reason"] for e in account["ledger"]] == ["reserve", "grant"]


async def test_same_key_with_a_different_body_is_rejected(client):
    await client.post("/jobs", json=BODY, headers=headers("key-00000002"))
    other = await client.post(
        "/jobs", json={**BODY, "text": "Something else."}, headers=headers("key-00000002")
    )

    assert other.status_code == 409
    assert other.json()["error"]["code"] == "idempotency_key_reused"
    assert (await client.get("/users/1")).json()["credits"] == 1000 - 40


async def test_concurrent_retries_with_one_key_charge_once(client):
    responses = []

    async def submit():
        responses.append(await client.post("/jobs", json=BODY, headers=headers("key-00000003")))

    async with anyio.create_task_group() as tg:
        for _ in range(10):
            tg.start_soon(submit)

    assert {r.json()["id"] for r in responses} == {responses[0].json()["id"]}
    assert sorted(r.status_code for r in responses) == [200] * 9 + [201]
    account = (await client.get("/users/1")).json()
    assert account["credits"] == 1000 - 40
    assert account["ledger_total"] == account["credits"]


async def test_keys_are_scoped_per_user(client):
    other_user = (await client.post("/users", json={"credits": 100})).json()["user_id"]
    a = await client.post("/jobs", json=BODY, headers=headers("key-00000004", user_id=1))
    b = await client.post("/jobs", json=BODY, headers=headers("key-00000004", user_id=other_user))

    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


async def test_a_user_cannot_read_another_users_job(client):
    job = (await client.post("/jobs", json=BODY, headers=headers("key-00000005"))).json()
    other_user = (await client.post("/users", json={"credits": 0})).json()["user_id"]

    response = await client.get(f"/jobs/{job['id']}", headers={"X-User-Id": str(other_user)})
    assert response.status_code == 404


def test_reserve_is_atomic_under_thread_contention(settings):
    """Direct domain test: 20 threads, one key, exactly one reservation."""
    from app.db import init_db

    init_db(settings.database_path)
    user = ledger.create_user(settings.database_path, 1000)
    results = []

    def worker():
        results.append(ledger.reserve(settings.database_path, user, "same-key-1", BODY, 40))

    import threading

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len({r.job_id for r in results}) == 1
    assert sum(not r.replayed for r in results) == 1
    assert ledger.get_account(settings.database_path, user)["credits"] == 960
