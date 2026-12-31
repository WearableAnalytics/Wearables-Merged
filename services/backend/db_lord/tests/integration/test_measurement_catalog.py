from datetime import UTC, datetime, timedelta
from uuid import uuid7

import pytest

from tests.fixtures.telemetry import source_key

pytestmark = pytest.mark.anyio

OVERVIEW = """
    SELECT patient_id, measurement, arraySort(groupUniqArrayArray(source_keys)), min(first_at), max(last_at)
    FROM analytics.patient_measurements GROUP BY patient_id, measurement ORDER BY patient_id, measurement
"""
READINGS = """
    SELECT patient_id, measurement,
        arraySort(groupUniqArrayIf(lower(hex(source_key)), source_key != toFixedString('', 32))),
        min(started_at), max(started_at)
    FROM analytics.readings GROUP BY patient_id, measurement ORDER BY patient_id, measurement
"""


async def test_the_overview_matches_the_readings(clickhouse_client, write_telemetry, integration_telemetry_repo):
    async def run(sql: str) -> str:
        response = await clickhouse_client.post("/", content=sql)
        assert response.status_code == 200, response.text
        return response.text

    start = datetime(2026, 1, 1, tzinfo=UTC)
    measurement = f"catalog_{uuid7().hex[:10]}"
    for source in ("watch", "ring"):
        await write_telemetry(
            [
                {
                    "measurement": measurement,
                    "patient_id": str(uuid7()),
                    "timestamp": (start + timedelta(hours=hour)).isoformat(),
                    "fields": {"value": hour, f"field_{hour % 3}": True},
                    "other_tags": {"source-key": source_key(source), "valueUnit": "1", "codeText": "x"}
                    if hour % 2
                    else {},
                }
                for hour in range(6)
            ]
        )

    overview = await run(OVERVIEW)
    assert source_key("watch") in overview and source_key("ring") in overview
    assert overview == await run(READINGS)
    [summary] = await integration_telemetry_repo.measurements(measurement=measurement)
    assert summary.field_keys == ["field_0", "field_1", "field_2", "ingestion_record_id", "value"]
    assert summary.tag_keys == ["codeText", "device-id", "device-id-reference", "source-key", "valueUnit"]
    assert summary.first_timestamp == datetime(2026, 1, 1, tzinfo=UTC)
