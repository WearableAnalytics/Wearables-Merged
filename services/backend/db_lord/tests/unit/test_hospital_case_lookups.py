"""Limit on different hospital case numbers per user. Digests only, no real numbers."""

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.postgres.orm import HospitalCaseLookup
from app.services import hospital_case_lookups

pytestmark = pytest.mark.anyio

HEADERS = {"X-Control-Service-Token": "synthetic-account-writer"}
START = 1_800_000_000


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(settings, "CONTROL_WRITE_TOKEN", HEADERS["X-Control-Service-Token"])
    now = {"value": START}
    monkeypatch.setattr(hospital_case_lookups, "current_time", lambda: now["value"])
    return now


async def look_up(client, case: int, user: str = "a"):
    response = await client.post(
        "/control/hospital-case-lookups",
        json={"user_hash": user * 64, "case_hash": f"{case:064x}"},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_eleventh_different_number_is_refused_and_repeats_are_free(client):
    for case in range(10):
        assert (await look_up(client, case))["allowed"]
    assert await look_up(client, 10) == {"allowed": False, "retry_after": 3600}
    for case in range(10):
        assert (await look_up(client, case))["allowed"]
    assert (await look_up(client, 10, user="b"))["allowed"]


async def test_each_number_frees_its_place_an_hour_after_its_first_lookup(client, clock):
    for case in range(10):
        clock["value"] = START + case * 60
        await look_up(client, case)
    clock["value"] = START + 3599
    assert (await look_up(client, 0))["allowed"]  # A repeat does not extend the hour.
    assert await look_up(client, 10) == {"allowed": False, "retry_after": 1}
    clock["value"] = START + 3600
    assert (await look_up(client, 10))["allowed"]
    assert await look_up(client, 11) == {"allowed": False, "retry_after": 60}


async def test_expired_rows_of_other_users_are_deleted(client, clock, db_session):
    await look_up(client, 1, user="a")
    clock["value"] = START + 3600
    await look_up(client, 2, user="b")
    assert list(await db_session.scalars(select(HospitalCaseLookup.user_hash))) == ["b" * 64]


async def test_only_the_backend_can_call_it_and_only_with_digests(client):
    body = {"user_hash": "a" * 64, "case_hash": "1" * 64}
    assert (await client.post("/control/hospital-case-lookups", json=body)).status_code == 401
    body["case_hash"] = "TEST-1"
    assert (await client.post("/control/hospital-case-lookups", json=body, headers=HEADERS)).status_code == 422
