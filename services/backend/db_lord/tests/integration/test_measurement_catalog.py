from datetime import UTC, datetime, timedelta
from uuid import uuid7

import pytest

from tests.fixtures.telemetry import CLICKHOUSE_SQL

pytestmark = pytest.mark.anyio

MIGRATION = CLICKHOUSE_SQL.parent / "migrations/010_measurement_catalog.sql"
CATALOG = """
    SELECT patient_id, measurement, arraySort(groupUniqArrayArray(field_keys)),
        arraySort(groupUniqArrayArray(tag_keys)), arraySort(groupUniqArrayArray(source_keys)),
        min(first_time_ns), max(last_time_ns)
    FROM analytics.measurement_catalog GROUP BY patient_id, measurement ORDER BY patient_id, measurement
"""
READINGS = """
    SELECT patient_id, measurement, arraySort(groupUniqArrayArray(CAST(mapKeys(fields), 'Array(String)'))),
        arraySort(groupUniqArrayArray(CAST(mapKeys(point_tags), 'Array(String)'))),
        arraySort(groupUniqArrayIf(point_tags['source-key'], mapContains(point_tags, 'source-key'))),
        min(storage_time_ns), max(storage_time_ns)
    FROM analytics.telemetry_points GROUP BY patient_id, measurement ORDER BY patient_id, measurement
"""


async def test_migration_fills_the_catalog_and_can_be_repeated(clickhouse_client, write_telemetry):
    async def run(sql: str) -> str:
        response = await clickhouse_client.post("/", content=sql)
        assert response.status_code == 200, response.text
        return response.text

    async def write(source: str) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        await write_telemetry(
            [
                {
                    "measurement": measurement,
                    "patient_id": str(uuid7()),
                    "timestamp": (start + timedelta(hours=hour)).isoformat(),
                    "fields": {"value": hour, f"field_{hour % 3}": True},
                    "other_tags": {"source-key": source} if hour % 2 else {},
                }
                for hour in range(6)
            ]
        )

    measurement = f"catalog_{uuid7().hex[:10]}"
    # An existing volume: readings, but no catalog yet.
    await run("DROP VIEW analytics.measurement_catalog_feed")
    await run("DROP TABLE analytics.measurement_catalog")
    await write("before")
    for _ in range(2):
        for statement in MIGRATION.read_text(encoding="utf-8").split(";\n"):
            if statement.strip():
                await run(statement)
    await write("after")

    catalog = await run(CATALOG)
    assert "before" in catalog and "after" in catalog
    assert catalog == await run(READINGS)
