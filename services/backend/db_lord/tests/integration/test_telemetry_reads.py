import csv
import io
import json
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest

from app.core.exceptions import TelemetryBusyError, TelemetryUnavailableError
from app.db.clickhouse import telemetry
from tests.fixtures.telemetry import source_key

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

START = datetime(2025, 3, 1, tzinfo=UTC)
END = START + timedelta(hours=4)


def reading(patient, measurement, minute, value, category="instantaneous", source="watch"):
    return {
        "patient_id": str(patient),
        "measurement": measurement,
        "timestamp": (START + timedelta(minutes=minute)).isoformat(),
        "fields": {"value": value},
        "other_tags": {"category": f"measurements.{category}", "source-key": source_key(source)},
    }


async def lines(repo, **query):
    blocks = [block async for block in repo.stream_lines(start=START, end=END, **query)]
    return [json.loads(line) for line in b"".join(blocks).splitlines()]


async def test_lines_keep_every_value(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    fields = {
        "value": 60.5,
        "count": 9223372036854775807,
        "text": 'Größe "x"\r\n\t\\ / \u2028 😀',
        "ok": True,
    }
    payload = {**reading(patient, "heart/rate", 1, 60.5), "fields": fields, "timestamp": "2025-03-01T00:00:00.123456Z"}
    await write_telemetry([payload])
    [item] = await lines(integration_telemetry_repo, tags={"patient_id": [str(patient)]})
    assert UUID(item["fields"]["ingestion_record_id"])
    fields["ingestion_record_id"] = item["fields"]["ingestion_record_id"]
    assert item == {
        "measurement": "heart/rate",
        "timestamp": "2025-03-01T00:00:00.123456Z",
        "tags": {"device-id": str(patient), "device-id-reference": f"Patient/{patient}", **payload["other_tags"]},
        "fields": fields,
    }
    assert list(item["fields"]) == sorted(fields)
    page = await integration_telemetry_repo.read_window(None, START, END, {"patient_id": [str(patient)]})
    assert page.items == [{**item, "timestamp": datetime(2025, 3, 1, 0, 0, 0, 123456, tzinfo=UTC)}]


async def test_patient_filter(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    await write_telemetry([reading(patient, "steps", 0, 5), reading(uuid7(), "steps", 1, 7)])
    tags = {"patient_id": [str(patient)]}
    items = await lines(integration_telemetry_repo, tags=tags, fields=["value"])
    assert [item["fields"] for item in items] == [{"value": 5}]
    assert await integration_telemetry_repo.latest_timestamp(tags=tags, start=START, end=END) == START
    assert await lines(integration_telemetry_repo, tags={"patient_id": ["not-a-uuid"]}) == []


async def test_filters_match_names_and_values_with_quotes(integration_telemetry_repo, write_telemetry):
    patient, odd = uuid7(), """a "b" 'c' \\d `e`"""
    payload = reading(patient, odd, 1, 7)
    payload["fields"][odd] = 8
    payload["other_tags"][f"{odd}!"] = odd
    await write_telemetry([payload, reading(patient, "steps", 1, 9)])
    tags = {"patient_id": [str(patient)], f"{odd}!": ["other", odd]}
    [item] = await lines(integration_telemetry_repo, measurement=odd, tags=tags, fields=[odd])
    assert item["measurement"] == odd and item["fields"] == {odd: 8}
    assert len((await export(integration_telemetry_repo, "csv", tags=tags)).splitlines()) == 2
    assert await lines(integration_telemetry_repo, tags={**tags, f"{odd}!": []}) == []


async def test_thinning_keeps_extremes_per_series_and_all_other_readings(integration_telemetry_repo, write_telemetry):
    patient, other = uuid7(), uuid7()
    payloads = []
    for minute in range(240):
        value = 60 + minute % 10
        payloads += [
            reading(patient, "heart-rate", minute, value, source="watch"),
            reading(patient, "heart-rate", minute, value + 100, source="ring"),
            reading(other, "heart-rate", minute, value + 200),
            reading(patient, "steps", minute, 1, category="cumulative"),
            reading(patient, "distance-delta", minute, 2),
        ]
    # Without a numeric `value` there is nothing to compare, so these stay.
    payloads += [{**reading(patient, "ecg", 5, 0), "fields": {"text": "x"}}]
    await write_telemetry(payloads)

    tags = {"patient_id": [str(patient), str(other)]}
    items = await lines(integration_telemetry_repo, tags=tags, max_points=16)

    def values(measurement, owner=patient, source="watch"):
        return [
            item["fields"].get("value")
            for item in items
            if item["measurement"] == measurement
            and UUID(item["tags"]["device-id"]) == owner
            and item["tags"]["source-key"] == source_key(source)
        ]

    # Eight time steps of 30 minutes, each with its lowest and highest reading.
    assert sorted(values("heart-rate")) == [60] * 8 + [69] * 8
    assert sorted(values("heart-rate", source="ring")) == [160] * 8 + [169] * 8
    assert sorted(values("heart-rate", owner=other)) == [260] * 8 + [269] * 8
    assert sum(values("steps")) == 240 and sum(values("distance-delta")) == 480
    assert values("ecg") == [None]


async def test_error_after_the_first_rows_fails_the_read(integration_telemetry_repo, caplog):
    sql = (
        "SELECT concat('{\"n\":', toString(number), '}'), throwIf(number = 3000000) FROM numbers(4000000) "
        "SETTINGS max_block_size = 10000 FORMAT TSVRaw"
    )
    received = 0
    with pytest.raises(TelemetryUnavailableError):
        async for block in integration_telemetry_repo.query_lines(sql):
            received += len(block)
    assert received
    assert "code 395, FUNCTION_THROW_IF_VALUE_IS_NON_ZERO" in caplog.text


async def export(repo, file_format, **query):
    return b"".join([data async for data in await repo.export(file_format, start=START, end=END, **query)])


async def test_csv_export_leaves_out_exact_copies(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    tags = {"patient_id": [str(patient)]}
    legacy = reading(patient, "weight", 3, 80)
    del legacy["other_tags"]["source-key"]
    await write_telemetry(
        [reading(patient, "step-count", 2, 8, "cumulative", source) for source in ("watch", "watch", "ring")]
        + [reading(patient, "step-count", 2, 9, "cumulative"), reading(patient, "step-count", 1, 7.5, "cumulative")]
        + [{**legacy, "fields": {"value": 80, "text": 'deep, "REM"\nü', "ok": True, "ingestion_upload_id": "a"}}]
        + [reading(uuid7(), "step-count", 1, 9, "cumulative")]
    )
    rows = list(csv.DictReader(io.StringIO((await export(integration_telemetry_repo, "csv", tags=tags)).decode())))
    assert sorted((row["measurement"], row["timestamp"][11:16], row["value"]) for row in rows) == [
        ("step-count", "00:01", "7.5"),
        ("step-count", "00:02", "8"),
        ("step-count", "00:02", "8"),
        ("step-count", "00:02", "9"),
        ("weight", "00:03", "80"),
    ]
    assert rows[0]["fields"] == "" and rows[0]["category"] == "measurements.cumulative"
    # Without the IDs of the import.
    assert json.loads(rows[-1]["fields"]) == {"ok": True, "text": 'deep, "REM"\nü'}
    assert {row["patient_id"] for row in rows} == {str(patient)}
    for source, count in ((source_key("ring"), 1), ("legacy", 1), ("other", 0)):
        file = await export(integration_telemetry_repo, "csv", tags={**tags, "source-key": [source]})
        assert len(file.splitlines()) == 1 + count


async def test_parquet_export_has_typed_columns(integration_telemetry_repo, write_telemetry, clickhouse_client):
    patient = uuid7()
    await write_telemetry(
        [
            reading(patient, "steps", 1, 7.5),
            {**reading(patient, "sleep", 1, 0), "fields": {"value": "REM", "ok": True, "ingestion_upload_id": "a"}},
        ]
    )
    content = await export(integration_telemetry_repo, "parquet", tags={"patient_id": [str(patient)]})
    columns = (
        "timestamp DateTime64(6, 'UTC'), measurement String, patient_id String, value Nullable(Float64), fields String"
    )
    for sql, body in [
        (f"CREATE OR REPLACE TABLE default.export ({columns}) ENGINE = Memory", b""),
        ("INSERT INTO default.export FORMAT Parquet", content),
        ("SELECT * FROM default.export FORMAT JSONEachRow", b""),
    ]:
        response = await clickhouse_client.post("/", params={"query": sql}, content=body)
        assert response.status_code == 200, response.text
    minute = {"timestamp": "2025-03-01 00:01:00.000000", "patient_id": str(patient)}
    # A value that is not a number stays in `fields`.
    assert [json.loads(line) for line in response.text.splitlines()] == [
        {**minute, "measurement": "sleep", "value": None, "fields": '{"ok":true,"value":"REM"}'},
        {**minute, "measurement": "steps", "value": 7.5, "fields": ""},
    ]


async def test_the_last_write_of_a_reading_is_kept(integration_telemetry_repo, write_telemetry, clickhouse_client):
    patient = uuid7()
    try:
        await clickhouse_client.post("/", content="SYSTEM STOP MERGES analytics.readings")
        for name, offset in (("first", 1), ("last", 3), ("late", 2)):
            sent = reading(patient, "steps", 1, 5)
            await write_telemetry([{**sent, "fields": {"value": 5, "source_name": name}, "offset": offset}])
        tags = {"patient_id": [str(patient)]}
        [row] = csv.DictReader(io.StringIO((await export(integration_telemetry_repo, "csv", tags=tags)).decode()))
        [item] = await lines(integration_telemetry_repo, tags=tags)
    finally:
        await clickhouse_client.post("/", content="SYSTEM START MERGES analytics.readings")
    assert json.loads(row["fields"])["source_name"] == item["fields"]["source_name"] == "last"


async def test_large_export_stays_below_the_memory_limit(integration_telemetry_repo, clickhouse_client, monkeypatch):
    patient, rows = uuid7(), 200_000
    response = await clickhouse_client.post(
        "/",
        params={"param_patient": str(patient)},
        content="INSERT INTO analytics.readings (patient_id, measurement, started_at, ended_at, value, attributes) "
        f"SELECT {{patient:UUID}}, 'heart-rate', toDateTime64({int(START.timestamp())}, 6, 'UTC') "
        f"+ toIntervalMillisecond(cityHash64(number) % {rows}) AS at, at, number, "
        "map('text', concat('\"', repeat('x', 4000), '\"')) "
        f"FROM numbers({rows})",
    )
    assert response.status_code == 200, response.text
    monkeypatch.setattr(telemetry.settings, "CLICKHOUSE_EXPORT_MEMORY_BYTES", 1_000_000_000)
    content = await export(integration_telemetry_repo, "csv", tags={"patient_id": [str(patient)]})
    times = [line.split(b",", 1)[0] for line in content.splitlines()[1:]]
    assert len(times) == rows and times == sorted(times)


async def test_failed_export_raises_before_the_download(
    integration_telemetry_repo, write_telemetry, monkeypatch, caplog
):
    await write_telemetry([reading(uuid7(), "steps", 1, 7)])
    monkeypatch.setattr(telemetry.settings, "CLICKHOUSE_EXPORT_MEMORY_BYTES", 1000)
    with pytest.raises(TelemetryUnavailableError):
        await integration_telemetry_repo.export("csv", start=START, end=END)
    assert "MEMORY_LIMIT_EXCEEDED" in caplog.text
    monkeypatch.undo()
    assert await export(integration_telemetry_repo, "csv")


async def test_second_export_waits_for_the_first(integration_telemetry_repo, monkeypatch):
    monkeypatch.setattr(telemetry, "EXPORT_QUEUE_SECONDS", 0.05)
    async with integration_telemetry_repo._export_slot:
        with pytest.raises(TelemetryBusyError):
            await integration_telemetry_repo.export("csv", start=START, end=END)
    assert await export(integration_telemetry_repo, "csv")


async def test_logged_query_ids_find_the_queries_in_clickhouse(integration_telemetry_repo, clickhouse_client, caplog):
    with pytest.raises(TelemetryUnavailableError):
        await integration_telemetry_repo.query("SELECT throwIf(1)")
    with pytest.raises(TelemetryUnavailableError):
        [block async for block in integration_telemetry_repo.query_lines("SELECT throwIf(1) FORMAT TSVRaw")]
    logged = re.findall(r"query ID (\S+)", caplog.text)
    await clickhouse_client.post("/", content="SYSTEM FLUSH LOGS query_log")
    found = await clickhouse_client.post("/", content="SELECT DISTINCT query_id FROM system.query_log")
    assert len(logged) == 2 and set(logged) <= set(found.text.split())
