import asyncio
import json
import textwrap
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from src.app import bundle, main
from src.app.db_lord_api import DbLordApi
from src.app.fhir import ObservationBuilder, category_for, default_mapping
from src.app.main import app, get_db_lord_api
from src.app.schemas import TelemetryPoint
from src.app.settings import settings

PATIENT = "01a117b8-513c-72c8-8428-094abe33dbd8"
OTHER = "019c62a0-0000-0000-0000-000000000000"
T0 = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


def point(minutes_ago, measurement="steps", value=10.0, *, device_id=PATIENT, reference=True, host="a", ingested=1):
    tags = {"category": "measurements.cumulative", "host": f"telegraf-{host}", "version": "1.0.0"}
    if device_id:
        tags["device-id"] = device_id
    if reference:
        tags["device-id-reference"] = f"Patient/{device_id or PATIENT}"
    return TelemetryPoint(
        measurement=measurement,
        timestamp=T0 - timedelta(minutes=minutes_ago),
        tags=tags,
        fields={"value": value, "t_ingested": ingested},
    )


class FakeDbLord:
    """Mimics db_lord's patient filter and newest-first ordering."""

    def __init__(self, points):
        self.points = points
        self.calls = []

    async def stream_telemetry(self, *, measurement, start, end=None, patient_id=None):
        self.calls.append({"measurement": measurement, "start": start, "end": end, "patient_id": patient_id})
        matching = [
            p
            for p in self.points
            if (measurement is None or p.measurement == measurement)
            and p.timestamp >= start
            and (end is None or p.timestamp < end)
            and patient_id in (None, p.patient_id)
        ]
        for p in sorted(matching, key=lambda p: p.timestamp, reverse=True):
            yield p

    async def latest_timestamp(self, *, measurement, start, end, patient_id):
        times = [
            p.timestamp
            for p in self.points
            if p.patient_id == patient_id and measurement in (None, p.measurement) and start <= p.timestamp < end
        ]
        return max(times, default=None)

    async def list_measurements(self):
        return [{"measurement": "steps", "field_keys": ["t_ingested", "value"]}]

    async def get_fhir_mapping(self, mapping_id):
        raise LookupError(mapping_id)

    async def get_dot_dependency_file(self, file_id):
        raise LookupError(file_id)


@pytest.fixture
def db_lord():
    fake = FakeDbLord(
        [
            point(0, value=5),
            # Same reading ingested twice by different Telegraf pods.
            point(10, value=7, host="a", ingested=1),
            point(10, value=7, host="b", ingested=2),
            # Older point that only carries the patient reference.
            point(20, value=9, device_id=None),
            # Old point that only carries device-id.
            point(30, value=3, reference=False),
            point(5, measurement="heart-rate", value=72),
            point(15, value=100, device_id=OTHER),
        ]
    )
    app.dependency_overrides[get_db_lord_api] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client(db_lord):
    return TestClient(app)


def test_patient_filter_reads_once_and_drops_copies(client, db_lord):
    r = client.get("/v1/measurements", params={"measurement": "steps", "patient_id": PATIENT})
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["value"] for i in items] == [5, 7, 9, 3]
    assert {i["patient_id"] for i in items} == {PATIENT}
    assert {call["patient_id"] for call in db_lord.calls} == {PATIENT}
    assert len({call["start"] for call in db_lord.calls}) == len(db_lord.calls)
    assert all("host" not in i["tags"] and "t_ingested" not in i["fields"] for i in items)


def test_patient_export_skips_empty_periods(client, db_lord):
    db_lord.points.append(point(3 * 365 * 24 * 60, value=1))
    params = {"measurement": "steps", "patient_id": PATIENT, "end": "2026-10-20T00:00:00Z"}
    items = client.get("/v1/measurements", params=params).json()["items"]
    assert [i["value"] for i in items] == [5, 7, 9, 3, 1]
    # Windows with the recent readings, the empty one before them, the old reading and the empty one before it.
    assert len(db_lord.calls) == 4


def test_without_start_all_data_is_read(client, db_lord):
    client.get("/v1/measurements", params={"measurement": "steps"})
    assert db_lord.calls[0]["start"] == datetime(2020, 1, 1, tzinfo=UTC)


def test_naive_times_are_utc_and_start_must_precede_end(client, db_lord):
    client.get("/v1/measurements", params={"start": "2026-10-01T00:00:00"})
    assert db_lord.calls[0]["start"] == datetime(2026, 10, 1, tzinfo=UTC)
    r = client.get("/v1/measurements", params={"start": "2026-10-02T00:00:00Z", "end": "2026-10-01T00:00:00Z"})
    assert r.status_code == 422


def test_paging_keeps_timestamps_together(client):
    first = client.get("/v1/measurements", params={"measurement": "steps", "limit": 1}).json()
    assert [i["value"] for i in first["items"]] == [5]
    assert first["has_more"] is True
    second = client.get(
        "/v1/measurements", params={"measurement": "steps", "limit": 1, "end": first["next_end"]}
    ).json()
    assert [i["value"] for i in second["items"]] == [7]


def test_all_measurements_of_a_patient(client):
    items = client.get("/v1/measurements", params={"patient_id": PATIENT}).json()["items"]
    assert [i["measurement"] for i in items] == ["steps", "heart-rate", "steps", "steps", "steps"]


@pytest.fixture
def export_upstream():
    """Serve export requests from `answer` and record them."""
    upstream = SimpleNamespace(requests=[], answer=httpx.Response(200))

    def handle(request):
        upstream.requests.append(request)
        if isinstance(upstream.answer, Exception):
            raise upstream.answer
        return upstream.answer

    db_lord_client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://db-lord")
    app.dependency_overrides[get_db_lord_api] = lambda: DbLordApi(db_lord_client)
    yield upstream
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("file_format", "media_type"), [("csv", "text/csv"), ("parquet", "application/vnd.apache.parquet")]
)
def test_export_files_are_passed_on_unchanged(export_upstream, file_format, media_type):
    content = bytes(range(256)) * 1000
    export_upstream.answer = httpx.Response(200, content=content, headers={"content-type": media_type})
    r = TestClient(app).get(
        f"/v1/measurements/export.{file_format}",
        params={"measurement": "steps", "patient_id": PATIENT, "source_key": "k", "end": "2026-10-01T00:00:00"},
    )
    assert r.status_code == 200 and r.content == content
    assert r.headers["content-type"].startswith(media_type)
    assert r.headers["content-disposition"] == f'attachment; filename="measurements.{file_format}"'
    [request] = export_upstream.requests
    assert request.url.path == f"/telemetry/export.{file_format}"
    assert dict(request.url.params) == {
        "measurement": "steps",
        "patient_id": PATIENT,
        "source-key": "k",
        "start": "2020-01-01T00:00:00+00:00",
        "end": "2026-10-01T00:00:00+00:00",
    }


@pytest.mark.parametrize(
    ("answer", "detail"),
    [
        (httpx.Response(503, json={"code": "telemetry_busy", "detail": "Try again later."}), "Try again later."),
        (httpx.Response(503, json={"code": "telemetry_unavailable", "detail": "x"}), "Telemetry export unavailable"),
        (httpx.Response(500, text="Internal Server Error"), "Telemetry export unavailable"),
        (httpx.ConnectError("refused"), "Telemetry export unavailable"),
    ],
)
def test_failed_export_is_an_error_and_not_a_file(export_upstream, answer, detail):
    export_upstream.answer = answer
    r = TestClient(app).get("/v1/measurements/export.csv")
    assert r.status_code == 503 and r.json() == {"detail": detail}


async def leave_during_export(file_format):
    """Request an export as a client that closes the connection at once, and return the status."""
    sent = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    path = f"/v1/measurements/export.{file_format}"
    scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []}
    await app(scope, receive, send)
    return sent[0]["status"]


def test_export_stops_when_the_client_leaves(export_upstream):
    stopped = []

    async def slow_file():
        try:
            await asyncio.sleep(60)
        finally:
            stopped.append(True)

    async def request():
        export_upstream.answer = slow_file()
        assert await leave_during_export("csv") == 499

    asyncio.run(request())
    assert stopped


@pytest.mark.asyncio
@pytest.mark.parametrize("waiting", [True, False])
async def test_fhir_export_stops_when_the_client_leaves(db_lord, monkeypatch, waiting):
    monkeypatch.setattr(main, "fhir_export_slot", asyncio.Semaphore(0 if waiting else 1))
    started = []

    async def slow_stream(**query):
        started.append(True)
        await asyncio.sleep(60)
        yield

    db_lord.stream_telemetry = slow_stream
    assert await leave_during_export("fhir") == 499
    assert bool(started) != waiting
    assert main.fhir_export_slot.locked() == waiting


def test_fhir_category_falls_back_to_the_mapping_that_knows_the_measurement():
    config = default_mapping()
    assert category_for(config, point(0, measurement="heart-rate")) == "measurements.instantaneous"
    assert category_for(config, point(0, measurement="steps")) == "measurements.cumulative"
    assert category_for(config, point(0, measurement="unknown")) == "measurements.cumulative"


def test_fhir_export_uses_default_mapping(client):
    r = client.get("/v1/measurements/export.fhir", params={"patient_id": PATIENT})
    assert r.status_code == 200
    bundle = json.loads(r.text)
    assert bundle["resourceType"] == "Bundle"
    observations = [e["resource"] for e in bundle["entry"]]
    assert len(observations) == 5
    heart_rate = next(o for o in observations if o["code"]["coding"][0]["code"] == "8867-4")
    assert heart_rate["resourceType"] == "Observation"
    assert heart_rate["subject"] == {"reference": f"Patient/{PATIENT}"}
    assert heart_rate["valueQuantity"]["value"] == 72
    assert heart_rate["valueQuantity"]["unit"] == "bpm"
    assert heart_rate["code"]["coding"][0]["code"] == "8867-4"
    assert heart_rate["effectiveDateTime"] == "2026-10-08T11:55:00Z"
    assert len({e["fullUrl"] for e in bundle["entry"]}) == 5


async def broken_stream(**query):
    yield point(0)
    raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")


async def rejected_stream(**query):
    request = httpx.Request("GET", "http://db-lord/telemetry/stream")
    raise httpx.HTTPStatusError("503", request=request, response=httpx.Response(503, request=request))
    yield


def test_failed_read_keeps_the_patient_id_out_of_the_log(client, db_lord, monkeypatch, caplog):
    async def rejected(**query):
        request = httpx.Request("GET", "http://db-lord/telemetry/stream", params={"patient_id": query["patient_id"]})
        httpx.Response(500, request=request).raise_for_status()
        yield

    monkeypatch.setattr(db_lord, "stream_telemetry", rejected)
    r = client.get("/v1/measurements", params={"patient_id": PATIENT})
    assert r.status_code == 503 and r.json() == {"detail": "Telemetry unavailable"}
    assert "db_lord_request_failed: HTTPStatusError" in caplog.text and PATIENT not in caplog.text


async def slow_stream(**query):
    yield point(0)
    await asyncio.sleep(60)


@pytest.mark.parametrize(
    ("stream", "status", "detail"),
    [
        (broken_stream, 503, "Telemetry export unavailable"),
        (rejected_stream, 503, "Telemetry export unavailable"),
        (slow_stream, 504, "The FHIR export took too long. Use a shorter time range or one patient"),
    ],
)
def test_failed_fhir_export_is_an_error_and_not_a_file(client, db_lord, monkeypatch, stream, status, detail):
    monkeypatch.setattr(main, "FHIR_EXPORT_SECONDS", 0.5)
    # Fail after a part of the file is written.
    monkeypatch.setattr(bundle, "BATCH_SIZE", 1)
    db_lord.stream_telemetry = stream
    r = client.get("/v1/measurements/export.fhir")
    assert r.status_code == status and r.json() == {"detail": detail}
    assert "content-disposition" not in r.headers


@pytest.mark.asyncio
async def test_one_fhir_export_runs_at_a_time(db_lord, monkeypatch):
    monkeypatch.setattr(main, "fhir_export_slot", asyncio.Semaphore(1))
    real, running, most = db_lord.stream_telemetry, 0, 0

    async def counted(**query):
        nonlocal running, most
        running += 1
        most = max(most, running)
        try:
            await asyncio.sleep(0.01)
            async for p in real(**query):
                yield p
        finally:
            running -= 1

    db_lord.stream_telemetry = counted
    url = "/v1/measurements/export.fhir"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        answers = await asyncio.gather(*(client.get(url) for _ in range(3)))
        assert [r.status_code for r in answers] == [200] * 3
        assert most == 1

        monkeypatch.setattr(main, "FHIR_QUEUE_SECONDS", 0.05)
        async with main.fhir_export_slot:
            busy = await client.get(url)
            assert (await client.get("/v1/measurements/types")).status_code == 200
        assert busy.status_code == 503
        assert busy.json() == {"detail": "Another export is still running. Try again in a few minutes."}
        assert (await client.get(url)).status_code == 200


def test_failed_fhir_export_frees_the_slot(client, db_lord):
    real, db_lord.stream_telemetry = db_lord.stream_telemetry, rejected_stream
    assert client.get("/v1/measurements/export.fhir").status_code == 503
    db_lord.stream_telemetry = real
    assert client.get("/v1/measurements/export.fhir").status_code == 200


def test_unavailable_mapping_fails_the_fhir_export(client, db_lord):
    async def unavailable(mapping_id):
        raise httpx.ConnectError("refused")

    db_lord.get_fhir_mapping = unavailable
    db_lord.points[-1].tags["mapping_id"] = "saved-mapping"
    assert client.get("/v1/measurements/export.fhir").status_code == 503


def test_fhir_export_is_complete_across_batches(client, monkeypatch):
    whole = client.get("/v1/measurements/export.fhir").text
    monkeypatch.setattr(bundle, "BATCH_SIZE", 2)
    assert client.get("/v1/measurements/export.fhir").text == whole
    assert len(json.loads(whole)["entry"]) == 6


def test_empty_fhir_export_is_a_valid_bundle(client):
    r = client.get("/v1/measurements/export.fhir", params={"measurement": "none"})
    assert r.json() == {"resourceType": "Bundle", "type": "collection", "entry": []}


def test_fhir_resource_ids_stay_the_same(client):
    """Researchers match repeated exports by these IDs."""
    entries = client.get("/v1/measurements/export.fhir", params={"measurement": "heart-rate"}).json()["entry"]
    assert [entry["resource"]["id"] for entry in entries] == ["52453562-613c-593f-bd2f-d7b8ea385401"]


def test_measurement_types(client):
    assert client.get("/v1/measurements/types").json() == [{"measurement": "steps", "field_keys": ["value"]}]


def test_openapi_documents_auth(client):
    spec = client.get("/openapi.json").json()
    assert set(spec["components"]["securitySchemes"]) == {"researcherToken", "session"}
    assert "/v1/measurements/export.csv" in spec["paths"]
    assert client.get("/docs").status_code == 200


def test_docs_pages_are_branded(client):
    for path in ("/docs", "/redoc"):
        page = client.get(path).text
        assert "<title>Extraction API | Charité Wearables platform</title>" in page
        assert "data:image/png;base64," in page
        assert "/openapi.json" in page


def test_patient_window_is_retried_when_db_lord_drops_the_connection(client, db_lord):
    real = db_lord.stream_telemetry
    failures = iter([True])

    async def flaky(**query):
        if next(failures, False):
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        async for p in real(**query):
            yield p

    db_lord.stream_telemetry = flaky
    items = client.get("/v1/measurements", params={"measurement": "steps", "patient_id": PATIENT}).json()["items"]
    assert [i["value"] for i in items] == [5, 7, 9, 3]


CANONICAL_MAPPING = (
    Path(__file__).parents[3] / "fhir-mapper-validator/config/mapping.yaml"
)


@pytest.mark.skipif(not CANONICAL_MAPPING.exists(), reason="monorepo mapper-validator checkout not available")
def test_default_fhir_mapping_matches_the_mapper_validator():
    mapper = yaml.safe_load(CANONICAL_MAPPING.read_text())
    ours = yaml.safe_load(settings.fhir_default_mapping_path.read_text())
    assert ours == mapper


@pytest.mark.asyncio
@pytest.mark.parametrize("sent_before_disconnect", [0, 2])
async def test_fhir_export_closes_its_file_when_the_client_leaves(db_lord, monkeypatch, sent_before_disconnect):
    files, messages = [], []
    write_bundle = main.write_bundle

    async def keep_file(*args):
        files.append(await write_bundle(*args))
        return files[0]

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        if len(messages) == sent_before_disconnect:
            raise OSError
        messages.append(message)

    monkeypatch.setattr(main, "write_bundle", keep_file)
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "GET", "headers": [], "query_string": b""}
    with pytest.raises(ClientDisconnect):
        await app({**scope, "path": "/v1/measurements/export.fhir"}, receive, send)
    assert files[0].closed


@pytest.mark.asyncio
async def test_fhir_export_file_is_encrypted(db_lord, monkeypatch):
    monkeypatch.setattr(bundle, "BATCH_SIZE", 2)
    readings = db_lord.stream_telemetry(measurement=None, start=T0 - timedelta(days=1))
    file = await bundle.write_bundle(readings, ObservationBuilder(db_lord))
    try:
        assert PATIENT in b"".join(bundle.read_bundle(file)).decode()
        file._file.seek(0)
        on_disk = file._file.read()
        with pytest.raises(zlib.error):
            zlib.decompressobj().decompress(on_disk)
    finally:
        file.close()
