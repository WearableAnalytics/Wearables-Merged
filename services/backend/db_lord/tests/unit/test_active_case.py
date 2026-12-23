"""One active case per patient, with the hospital case number it was created from."""

from uuid import uuid4

import pytest

pytestmark = pytest.mark.anyio


async def open_case(client, patient, number):
    response = await client.post(f"/patients/{patient['id']}/active-case", json={"hospital_case_id": number})
    assert response.status_code == 200, response.text
    return response.json()


async def test_an_active_case_is_reused_and_keeps_its_number(client, patient_factory):
    patient = await patient_factory()
    first = await open_case(client, patient, "TEST-1")
    assert first["created"] is True
    assert first["case"]["hospital_case_id"] == "TEST-1"
    assert first["case"]["status"] == "PLANNED"

    second = await open_case(client, patient, "TEST-2")
    assert second == {"created": False, "case": first["case"]}
    listed = (await client.get(f"/patients/{patient['id']}/cases")).json()
    assert listed == [first["case"]]


@pytest.mark.parametrize("status", ["COMPLETED", "ARCHIVED", "OTHER"])
async def test_a_case_that_is_not_active_is_not_reused(client, patient_factory, case_factory, status):
    patient = await patient_factory()
    old = await case_factory(patient_id=patient["id"], status=status)
    result = await open_case(client, patient, "TEST-1")
    assert result["created"] is True
    assert result["case"]["id"] != str(old["id"])


async def test_an_ongoing_case_without_a_number_is_reused_unchanged(client, patient_factory, case_factory):
    patient = await patient_factory()
    old = await case_factory(patient_id=patient["id"], status="ONGOING")
    result = await open_case(client, patient, "TEST-1")
    assert result["created"] is False
    assert result["case"]["id"] == str(old["id"])
    assert result["case"]["hospital_case_id"] is None


async def test_unknown_patients_missing_numbers_and_other_callers_are_refused(client, patient_factory):
    body = {"hospital_case_id": "TEST-1"}
    assert (await client.post(f"/patients/{uuid4()}/active-case", json=body)).status_code == 404
    path = f"/patients/{(await patient_factory())['id']}/active-case"
    assert (await client.post(path, json={"hospital_case_id": ""})).status_code == 422
    assert (await client.post(path, json={"hospital_case_id": "1" * 65})).status_code == 422
    refused = await client.post(path, json=body, headers={"X-Legacy-Operator-Token": "wrong"})
    assert refused.status_code == 401
