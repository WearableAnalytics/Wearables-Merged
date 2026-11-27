"""Verify the ClickHouse backend through db_lord's REST interface."""

import asyncio
from uuid import uuid4

import httpx
from app.core.config import settings
from app.db.postgres.engine import AsyncSessionLocal
from app.main import app
from sqlalchemy import text

YEARS = {"start": "2025-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}


async def main():
    scope = settings.TELEMETRY_SCOPE_ID
    dataset, patient, case, subject, pseudocase = [uuid4() for _ in range(5)]
    params = {
        "scope": scope,
        "dataset": dataset,
        "patient": patient,
        "case": case,
        "subject": subject,
        "pseudocase": pseudocase,
        "code": str(scope),
    }
    async with AsyncSessionLocal.begin() as session:
        for sql in (
            "INSERT INTO patients (id, charite_id, name) VALUES (:patient, :patient, 'Synthetic fixture')",
            "INSERT INTO cases (id, patient_id, status) VALUES (:case, :patient, 'PLANNED')",
            "INSERT INTO telemetry.scope VALUES (:scope, :code)",
            "INSERT INTO telemetry.dataset VALUES (:scope, :dataset, 'reader_fixture')",
            "INSERT INTO telemetry.bucket_alias VALUES (:scope, 'measurements', :dataset)",
            "INSERT INTO telemetry.subject VALUES (:scope, :subject, :patient)",
            "INSERT INTO telemetry.case_identity VALUES (:scope, :pseudocase, :subject, :case, :patient)",
        ):
            await session.execute(text(sql), params)

    point = {
        **{
            name: str(uuid4())
            for name in (
                "device_id",
                "wearable_id",
                "mapping_id",
                "dot_dependency_file_id",
            )
        },
        "patient_id": str(patient),
        "case_id": str(case),
        "measurement": "fixture's measurement",
        "timestamp": "2025-01-02T03:04:05.123456Z",
        "other_tags": {"device-id": "synthetic device's ID"},
        "fields": {
            "signed": 9223372036854775807,
            "count": 1,
            "active": False,
            "text": "x,y",
        },
    }

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://db-lord",
            headers={"X-Legacy-Operator-Token": settings.LEGACY_OPERATOR_TOKEN},
        ) as client,
    ):
        reply = await client.post("/telemetry/", json=point)
        assert reply.status_code == 201, reply.text
        updates = [
            {**point, "fields": {"count": 2}},
            {
                **point,
                "other_tags": {"device-id": "second fixture"},
                "fields": {"count": 3},
            },
            {**point, "timestamp": "2025-01-01T01:00:00Z", "fields": {"count": 4}},
        ]
        reply = await client.post("/telemetry/batch", json=updates)
        assert reply.status_code == 201, reply.text

        filters = {**YEARS, "measurement": point["measurement"], "limit": 1}
        reply = await client.get("/telemetry/", params=filters)
        assert reply.status_code == 200, reply.text
        first = reply.json()
        assert first["has_more"] and len(first["items"]) == 2, first
        reply = await client.get(
            "/telemetry/", params={**filters, "end": first["next_end"]}
        )
        second = reply.json()
        assert not second["has_more"] and second["items"][0]["fields"] == {
            "count": 4
        }, second
        full = next(
            item
            for item in first["items"]
            if item["tags"]["device-id"] == point["other_tags"]["device-id"]
        )
        assert full["fields"] == {**point["fields"], "count": 2}, full

        raw = await client.get(
            "/telemetry/raw",
            params={
                **filters,
                "limit": 100,
                "device-id": point["other_tags"]["device-id"],
                "fields": "count",
            },
        )
        assert [row["value"] for row in raw.json()["items"]] == [2, 4], raw.text
        stream = await client.get("/telemetry/stream", params=filters)
        assert stream.status_code == 200 and len(stream.text.splitlines()) == 1, (
            stream.text
        )
        ready = await client.get("/readyz")
        assert ready.status_code == 200, ready.text
        repo = app.state.telemetry_service.repo
        assert await repo.list_measurements() == [point["measurement"]]
        schema = await repo.describe_measurement(point["measurement"])
        assert schema.field_keys == {"count", "text", "active", "signed"}, schema
        assert await repo.get_measurement_tag_values(
            point["measurement"], "device-id"
        ) == [
            "second fixture",
            point["other_tags"]["device-id"],
        ]


if __name__ == "__main__":
    asyncio.run(main())
