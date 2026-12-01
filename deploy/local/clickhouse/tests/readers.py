"""Verify the ClickHouse backend through db_lord's REST interface.

Fixture rows are inserted into analytics.telemetry_events directly, so the
ClickHouse login needs INSERT on that table (for example telemetry_admin).
"""

import asyncio
import json
from datetime import datetime
from uuid import uuid4

import httpx
from app.core.config import settings
from app.db.clickhouse.telemetry import ns
from app.db.postgres.engine import AsyncSessionLocal
from app.main import app
from sqlalchemy import text

YEARS = {"start": "2025-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}
MEASUREMENT = "fixture's measurement"
KINDS = {
    bool: "boolean_fields",
    int: "integer_fields",
    float: "float_fields",
    str: "string_fields",
}


def event(params, point_id, device, at, fields, offset):
    """Build a typed-topic row as the adapter would write it."""
    storage_ns = ns(datetime.fromisoformat(at))
    row = {kind: {} for kind in KINDS.values()} | {"unsigned_fields": {}}
    for name, value in fields.items():
        row[KINDS[type(value)]][name] = value
    return row | {
        "schema_version": 1,
        "delivery_id": str(uuid4()),
        "observation_id": str(point_id),
        "point_id": str(point_id),
        "scope_id": str(params["scope"]),
        "dataset_id": str(params["dataset"]),
        "subject_key": str(params["subject"]),
        "case_key": str(params["pseudocase"]),
        "event_time_ns": storage_ns,
        "storage_time_ns": storage_ns,
        "time_precision": "us",
        "identity_quality": "resolved",
        "measurement": MEASUREMENT,
        "tags": {"device-id": device},
        "source_row": 0,
        "source_row_count": 1,
        "typed_partition": 0,
        "typed_offset": offset,
    }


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

    first_point, second_point, early_point = uuid4(), uuid4(), uuid4()
    device = "synthetic device's ID"
    fields = {"signed": 9223372036854775807, "count": 1, "active": False, "text": "x,y"}
    replayed = event(
        params, first_point, device, "2025-01-02T03:04:05.123456Z", fields, 1
    )
    events = [
        replayed,
        event(
            params,
            first_point,
            device,
            "2025-01-02T03:04:05.123456Z",
            {**fields, "count": 2},
            2,
        ),
        event(
            params,
            second_point,
            "second fixture",
            "2025-01-02T03:04:05.123456Z",
            {"count": 3},
            3,
        ),
        event(params, early_point, device, "2025-01-01T01:00:00Z", {"count": 4}, 4),
        # A redelivery at the same typed offset (a Kafka engine re-read) changes nothing.
        replayed,
    ]

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://db-lord",
            headers={"X-Legacy-Operator-Token": settings.LEGACY_OPERATOR_TOKEN},
        ) as client,
    ):
        repo = app.state.telemetry_service.repo
        insert = await repo.client.post(
            "/",
            params={
                "query": "INSERT INTO analytics.telemetry_events FORMAT JSONEachRow"
            },
            content="\n".join(json.dumps(row) for row in events),
        )
        insert.raise_for_status()
        point = {
            name: str(uuid4())
            for name in (
                "device_id",
                "wearable_id",
                "mapping_id",
                "dot_dependency_file_id",
            )
        }
        point.update(
            patient_id=str(patient),
            case_id=str(case),
            measurement=MEASUREMENT,
            fields={"count": 1},
        )
        reply = await client.post("/telemetry/", json=point)
        assert reply.status_code == 400, reply.text

        filters = {**YEARS, "measurement": MEASUREMENT, "limit": 1}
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
            item for item in first["items"] if item["tags"]["device-id"] == device
        )
        assert full["fields"] == {**fields, "count": 2}, full

        raw = await client.get(
            "/telemetry/raw",
            params={
                **filters,
                "limit": 100,
                "device-id": device,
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
        assert await repo.list_measurements() == [MEASUREMENT]
        schema = await repo.describe_measurement(MEASUREMENT)
        assert schema.field_keys == {"count", "text", "active", "signed"}, schema
        assert await repo.get_measurement_tag_values(MEASUREMENT, "device-id") == [
            "second fixture",
            device,
        ]


if __name__ == "__main__":
    asyncio.run(main())
