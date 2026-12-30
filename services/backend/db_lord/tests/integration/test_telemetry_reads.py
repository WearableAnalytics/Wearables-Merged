import csv
import io
import json
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest

from app.core.exceptions import TelemetryBusyError, TelemetryUnavailableError
from app.db.clickhouse import telemetry
from app.db.clickhouse.export import export_settings, export_sql
from tests.fixtures.telemetry import DATASET_ID, SCOPE_ID

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

START = datetime(2025, 3, 1, tzinfo=UTC)
END = START + timedelta(hours=4)


def reading(patient, measurement, minute, value, category="instantaneous", source="watch"):
    return {
        "patient_id": str(patient),
        "measurement": measurement,
        "timestamp": (START + timedelta(minutes=minute)).isoformat(),
        "fields": {"value": value},
        "other_tags": {"category": f"measurements.{category}", "source-key": source},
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
        "none": None,
    }
    payload = {**reading(patient, "heart/rate", 1, 60.5), "fields": fields, "timestamp": "2025-03-01T00:00:00.123456Z"}
    payload["other_tags"]["note"] = 'a "b"\r\n/ü'
    await write_telemetry([payload])
    [item] = await lines(integration_telemetry_repo, tags={"patient_id": [str(patient)]})
    assert item == {
        "measurement": "heart/rate",
        "timestamp": "2025-03-01T00:00:00.123456Z",
        "tags": {"patient_id": str(patient), **payload["other_tags"]},
        "fields": fields,
    }
    assert list(item["fields"]) == sorted(fields)
    page = await integration_telemetry_repo.read_window(None, START, END, {"patient_id": [str(patient)]})
    assert page.items == [{**item, "timestamp": datetime(2025, 3, 1, 0, 0, 0, 123456, tzinfo=UTC)}]


async def test_patient_filter_uses_the_column(integration_telemetry_repo, write_telemetry, clickhouse_client):
    patient = uuid7()
    row = {
        "scope_id": str(SCOPE_ID),
        "dataset_id": str(DATASET_ID),
        "patient_id": str(patient),
        "measurement": "steps",
        "storage_time_ns": str(int(START.timestamp()) * 10**9),
        "point_id": str(uuid7()),
        "point_tags": {"device-id": str(patient)},
        "fields": {"value": "5"},
        "value": 5,
        "typed_offset": 0,
    }
    response = await clickhouse_client.post(
        "/", content="INSERT INTO analytics.telemetry_points FORMAT JSONEachRow\n" + json.dumps(row)
    )
    assert response.status_code == 200, response.text
    await write_telemetry([reading(uuid7(), "steps", 1, 7)])
    tags = {"patient_id": [str(patient)]}
    assert [item["fields"] for item in await lines(integration_telemetry_repo, tags=tags)] == [{"value": 5}]
    assert await integration_telemetry_repo.latest_timestamp(tags=tags, start=START, end=END) == START
    assert await lines(integration_telemetry_repo, tags={"patient_id": ["not-a-uuid"]}) == []


async def test_filters_match_names_and_values_with_quotes(integration_telemetry_repo, write_telemetry):
    patient, odd = uuid7(), """a "b" 'c' \\d `e`"""
    payload = reading(patient, odd, 1, 7)
    payload["fields"][odd] = 8
    payload["other_tags"][odd] = odd
    await write_telemetry([payload, reading(patient, "steps", 1, 9)])
    tags = {"patient_id": [str(patient)], odd: ["other", odd]}
    [item] = await lines(integration_telemetry_repo, measurement=odd, tags=tags, fields=[odd])
    assert item["measurement"] == odd and item["fields"] == {odd: 8}
    assert len((await export(integration_telemetry_repo, "csv", tags=tags)).splitlines()) == 2
    assert await lines(integration_telemetry_repo, tags={**tags, odd: []}) == []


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
            and UUID(item["tags"]["patient_id"]) == owner
            and item["tags"]["source-key"] == source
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


async def test_csv_export_leaves_out_copies(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    tags = {"patient_id": [str(patient)]}
    record = {"value": 8, "source_record_id": "r1"}
    await write_telemetry(
        [
            {**reading(patient, "steps", 2, 0, "cumulative", source), "fields": fields} | extra
            for source, fields, extra in [
                ("watch", {**record, "revision": 1}, {}),
                # The same record sent again, with other details and another tag.
                ("watch", {**record, "revision": 1}, {"other_tags": {"source-key": "watch", "category": "x"}}),
                ("ring", record, {}),
            ]
        ]
        + [reading(patient, "steps", 1, 7.5, "cumulative")]
        + [{**reading(patient, "sleep", 1, 0), "fields": {"value": 'deep, "REM"\nü', "ok": True}}]
        + [reading(uuid7(), "steps", 1, 9)]
    )
    rows = list(csv.DictReader(io.StringIO((await export(integration_telemetry_repo, "csv", tags=tags)).decode())))
    assert [(row["measurement"], row["timestamp"][11:16], row["value"]) for row in rows] == [
        ("sleep", "00:01", 'deep, "REM"\nü'),
        ("steps", "00:01", "7.5"),
        ("steps", "00:02", "8"),
        ("steps", "00:02", "8"),
    ]
    assert json.loads(rows[0]["fields"]) == {"ok": True}
    assert rows[1]["fields"] == "" and rows[1]["category"] == "measurements.cumulative"
    assert {row["patient_id"] for row in rows} == {str(patient)}
    ring = await export(integration_telemetry_repo, "csv", tags={**tags, "source-key": ["ring"]})
    assert len(ring.splitlines()) == 2
    legacy = await export(integration_telemetry_repo, "csv", tags={**tags, "source-key": ["legacy"]})
    assert len(legacy.splitlines()) == 1


async def test_csv_export_leaves_out_the_fields_of_the_import(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    kept = {"source_id": "phone", "text": 'a "b" ingestion_', "ok": True}

    def sent(minute, source, upload):
        fields = {"value": 8, **kept, "ingestion_upload_id": upload, "ingestion_raw_sha256": "0" * 64}
        return {**reading(patient, "steps", minute, 0, source=source), "fields": fields}

    # Readings without a source key are compared by all their fields, so the last two are not copies.
    await write_telemetry([sent(1, "watch", "a"), sent(2, "legacy", "a"), sent(2, "legacy", "b")])
    content = await export(integration_telemetry_repo, "csv", tags={"patient_id": [str(patient)]})
    rows = list(csv.DictReader(io.StringIO(content.decode())))
    assert [(row["value"], json.loads(row["fields"])) for row in rows] == [("8", kept)] * 3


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


async def test_export_keeps_one_copy_among_readings_of_the_same_time(integration_telemetry_repo, write_telemetry):
    patient = uuid7()
    records = [{"value": value, "source_record_id": f"r{value}"} for value in (1, 2, 3)]
    # Copies differ in a tag, so they are separate points, in an order given by their point IDs.
    await write_telemetry(
        [
            {
                **reading(patient, "steps", 1, 0),
                "fields": record,
                "other_tags": {"source-key": "watch", "category": f"x{copy}"},
            }
            for copy in range(4)
            for record in records
        ]
    )
    content = await export(integration_telemetry_repo, "csv", tags={"patient_id": [str(patient)]})
    assert sorted(row["value"] for row in csv.DictReader(io.StringIO(content.decode()))) == ["1", "2", "3"]


async def test_export_keeps_the_last_write_and_the_first_copy(integration_telemetry_repo, clickhouse_client):
    patient, other = sorted((uuid7(), uuid7()))
    minute, month = 60 * 10**9, 40 * 86_400 * 10**9

    def row(point, after, record, name, offset=0, owner=patient, measurement="steps", source="watch", **fields):
        return {
            "scope_id": str(SCOPE_ID),
            "dataset_id": str(DATASET_ID),
            "patient_id": str(owner),
            "measurement": measurement,
            "storage_time_ns": telemetry.ns(START) + after,
            "point_id": str(UUID(int=point)),
            "point_tags": {"category": name} | ({"source-key": source} if source else {}),
            "fields": {key: json.dumps(value) for key, value in {"source_record_id": record, **fields}.items()},
            "typed_offset": offset,
        }

    # The two lists are separate parts of the table. Each reading has its name in the category.
    parts = [
        [
            row(1, 0, "a", "replaced", offset=1),
            row(2, minute + 200, "b", "later copy"),
            row(3, 2 * minute, "c", "same time 1"),
            row(5, 3 * minute, "e", "replaced", offset=1),
            row(6, 3 * minute, "e", "not a copy of the last write"),
            row(7, 4 * minute, "f", "legacy 1", source=None, value=1),
            row(1, 0, "a", "other measurement", measurement="weight"),
            row(9, month, "g", "later copy"),
        ],
        [
            row(1, 0, "a", "last write", offset=2),
            row(4, minute + 100, "b", "first copy"),
            row(4, 2 * minute, "d", "same time 2"),
            row(5, 3 * minute, "x", "last write of 5", offset=2),
            row(8, 4 * minute, "f", "legacy copy", source=None, value=1),
            row(9, 4 * minute, "f", "legacy 2", source=None, value=2),
            row(1, 0, "a", "other patient", owner=other),
            row(8, month, "g", "first copy of the next month"),
        ],
    ]
    try:
        await clickhouse_client.post("/", content="SYSTEM STOP MERGES analytics.telemetry_points")
        for part in parts:
            content = "INSERT INTO analytics.telemetry_points FORMAT JSONEachRow\n" + "\n".join(map(json.dumps, part))
            response = await clickhouse_client.post("/", content=content)
            assert response.status_code == 200, response.text
        file = await integration_telemetry_repo.export(
            "csv", start=START, end=START + timedelta(days=60), tags={"patient_id": [str(patient), str(other)]}
        )
        content = b"".join([data async for data in file]).decode()
    finally:
        await clickhouse_client.post("/", content="SYSTEM START MERGES analytics.telemetry_points")
    assert [row["category"] for row in csv.DictReader(io.StringIO(content))] == [
        "last write",
        "first copy",
        "same time 1",
        "same time 2",
        "last write of 5",
        "not a copy of the last write",
        "legacy 1",
        "legacy 2",
        "first copy of the next month",
        "other measurement",
        "other patient",
    ]


async def test_large_export_is_sorted_on_disk(integration_telemetry_repo, clickhouse_client, monkeypatch):
    patient, rows = uuid7(), 200_000
    response = await clickhouse_client.post(
        "/",
        params={"param_patient": str(patient)},
        content="INSERT INTO analytics.telemetry_points SELECT "
        f"'{SCOPE_ID}', '{DATASET_ID}', {{patient:UUID}}, 'heart-rate', {int(START.timestamp())} * 1000000000 "
        f"+ cityHash64(number) % {rows} * 1000000, generateUUIDv4(), map('source-key', 'watch'), "
        "map('value', toString(number), 'text', concat('\"', repeat('x', 4000), '\"')), number, 0 "
        f"FROM numbers({rows})",
    )
    assert response.status_code == 200, response.text
    monkeypatch.setattr(telemetry.settings, "CLICKHOUSE_EXPORT_MEMORY_BYTES", 1_000_000_000)
    content = await export(integration_telemetry_repo, "csv", tags={"patient_id": [str(patient)]})
    times = [line.split(b",", 1)[0] for line in content.splitlines()[1:]]
    assert len(times) == rows and times == sorted(times)
    await clickhouse_client.post("/", content="SYSTEM FLUSH LOGS")
    response = await clickhouse_client.post(
        "/",
        content="SELECT max(ProfileEvents['ExternalSortWritePart']) FROM system.query_log "
        "WHERE type = 'QueryFinish' AND query LIKE '%fields_text%'",
    )
    assert int(response.text) > 0


async def test_export_does_not_open_all_parts_of_the_table_at_once(write_telemetry, clickhouse_client):
    await write_telemetry([reading(uuid7(), "steps", 1, 7)])
    response = await clickhouse_client.post(
        "/",
        params={**export_settings(10**9), "param_scope": str(SCOPE_ID), "param_dataset": str(DATASET_ID)},
        content="EXPLAIN PLAN actions = 1 "
        + export_sql("csv", ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}"]),
    )
    assert "ReadType: Default" in response.text, response.text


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
