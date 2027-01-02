"""The route that says who may view a patient. The rules run on PostgreSQL: test_account_flow_postgres.py."""

from uuid import uuid4

import pytest

from app.core.config import settings
from app.db.postgres.repos.patient_repo import PatientRepo

pytestmark = pytest.mark.anyio


async def test_the_route_asks_for_this_patient_user_and_scope(client, monkeypatch):
    asked = []

    async def may_view(_self, *question):
        asked.append(question)
        return True

    monkeypatch.setattr(PatientRepo, "may_view", may_view)
    patient, user, scope = uuid4(), uuid4(), uuid4()
    path = f"/patients/{patient}/viewers/{user}"

    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", None)
    assert (await client.get(path)).json() == {"allowed": False}
    assert asked == []

    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", scope)
    assert (await client.get(path)).json() == {"allowed": True}
    assert asked == [(patient, user, scope)]
    assert (await client.get(path, headers={"X-Legacy-Operator-Token": "wrong"})).status_code == 401
