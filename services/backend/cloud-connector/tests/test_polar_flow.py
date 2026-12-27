"""AccessLink v3 contract checks with synthetic provider responses and a real local store."""

import asyncio
import hashlib
import hmac
import json
import base64
import csv
import io
import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import get_settings
from app.kafka_publisher import get_publisher
from app.outbox import OutboxQueue, get_outbox
from app.polar_events import deliver_next
from app.providers.polar import DAILY_EVENTS, PolarProvider
from app.security import verify_case_verification_token
from app.storage import ConnectionStore, get_store


class TestPublisher:
    __test__ = False

    def __init__(self):
        self.payloads = []
        self.available = True

    def publish_payload(self, payload, flush_timeout=5.0):
        if self.available:
            self.payloads.append(payload)
        return self.available


@pytest.fixture
def setup(monkeypatch, tmp_path):
    for key in ("POLAR_CLIENT_ID", "POLAR_CLIENT_SECRET", "POLAR_WEBHOOK_SECRET"):
        monkeypatch.setenv(key, "fixture")
    get_settings.cache_clear()
    store = ConnectionStore(str(tmp_path / "links.json"))
    publisher = TestPublisher()
    main.app.dependency_overrides.update(
        {
            get_store: lambda: store,
            get_outbox: lambda: OutboxQueue(str(tmp_path / "outbox")),
            get_publisher: lambda: publisher,
            verify_case_verification_token: lambda: {"patientId": "case-a"},
        }
    )
    yield TestClient(main.app), store, publisher
    main.app.dependency_overrides.clear()


def mock_polar(monkeypatch, handler):
    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs)
    )


def start(client):
    r = client.post("/auth/polar/login")
    assert r.status_code == 200
    return r.json()["state"]


def callback(client, state):
    return client.get("/callback", params={"state": state, "code": "test", "format": "json"})


def sign_event(client, data, *, valid=True):
    body = json.dumps(data).encode()
    signature = hmac.new(b"fixture", body, hashlib.sha256).hexdigest()
    return client.post(
        "/webhooks/polar",
        content=body,
        headers={
            "content-type": "application/json",
            "polar-webhook-event": data["event"],
            "polar-webhook-signature": signature if valid else "bad",
        },
    )


def test_source_switch_blocks_other_path_and_stale_requests(setup, tmp_path):
    client, store, _ = setup
    route = "/polar/source"
    selected = client.put(route).json()
    assert selected["mode"] == "bluetooth"
    assert client.put(route).json() == selected
    assert client.post("/auth/polar/login").status_code == 409
    restored = ConnectionStore(str(tmp_path / "links.json"))
    assert restored.polar_source("case-a") == selected
    assert restored.polar_source("case-b") == {"mode": "none"}
    assert client.delete(route, params={"selection_id": selected["id"]}).json() == {"mode": "none"}
    state = start(client)
    pending = client.get(route).json()
    assert pending["mode"] == "pending"
    assert client.put(route).status_code == 409
    assert client.delete(route, params={"selection_id": pending["id"]}).status_code == 200
    renewed = client.put(route).json()
    assert renewed["id"] != selected["id"]
    assert client.delete(route, params={"selection_id": selected["id"]}).status_code == 409
    assert callback(client, state).status_code == 409
    assert client.get(route).json() == renewed


@pytest.mark.asyncio
async def test_cluster_keys_enable_cloud_without_restart_and_keep_bluetooth_available(setup, monkeypatch, tmp_path):
    client, store, publisher = setup
    mounted = tmp_path / "secret"
    mounted.mkdir()
    monkeypatch.setenv("POLAR_SECRET_DIR", str(mounted))
    monkeypatch.setenv("POLAR_REQUIRE_WEBHOOK", "true")
    get_settings.cache_clear()
    def capabilities():
        return client.get("/providers").json()["capabilities"]["polar"]

    assert not capabilities()["connection_enabled"]
    selection = client.put("/polar/source").json()
    assert selection["mode"] == "bluetooth"
    assert client.post("/auth/polar/login").status_code == 503
    client.delete("/polar/source", params={"selection_id": selection["id"]}).raise_for_status()
    for name in ("POLAR_CLIENT_ID", "POLAR_CLIENT_SECRET"):
        (mounted / name).write_text("fixture")
    assert not capabilities()["backfill_enabled"]
    assert sign_event(client, {"event": "PING"}).json()["signature_verified"] is False
    signing_key = mounted / "POLAR_WEBHOOK_SECRET"
    signing_key.write_text("fixture")
    assert capabilities()["connection_enabled"] and capabilities()["backfill_enabled"]
    assert sign_event(client, {"event": "PING"}).json()["signature_verified"] is True
    state = start(client)
    (mounted / "POLAR_CLIENT_ID").unlink()
    assert callback(client, state).status_code == 503
    store.save_connection("polar", "case-a", "482", "fixture")
    preference = store.set_local_health_sync_enabled("case-a", False)
    assert ConnectionStore(str(tmp_path / "links.json")).get_patient_preferences("case-a") == preference
    assert sign_event(client, {"event": "EXERCISE", "user_id": 482, "entity_id": "workout",
                               "timestamp": datetime.now(timezone.utc).isoformat()}).status_code == 503
    assert store.next_polar_event() is None
    assert client.post("/sync/polar", json={"patient_id": "case-a"}).status_code == 503
    assert client.post("/sync/polar/history", json={"patient_id": "case-a", "days": 7}).status_code == 503
    assert client.post("/connections/polar/case-a/refresh").status_code == 503
    assert (await main.run_periodic_sync_once(store=store, publisher=publisher))["skipped"] == 1


def test_cannot_switch_while_callback_registers_with_polar(setup):
    client, store, _ = setup
    start(client)
    selection_id = client.get("/polar/source").json()["id"]
    store.begin_polar_exchange("case-a", selection_id)
    try:
        assert client.delete("/polar/source", params={"selection_id": selection_id}).status_code == 409
        assert client.put("/polar/source").status_code == 409
        assert client.post("/auth/polar/login").status_code == 409
    finally:
        store.end_polar_exchange("case-a")


@pytest.mark.asyncio
async def test_link_event_restart_delivery_and_disconnect(setup, monkeypatch, tmp_path):
    client, store, publisher = setup
    requests = []

    def polar(req):
        requests.append(req)
        if req.url.path == "/v2/oauth2/token":
            return httpx.Response(200, json={"access_token": "opaque", "x_user_id": 482, "expires_in": 90000})
        assert req.headers["authorization"] == "Bearer opaque"
        if req.url.path == "/v3/users" and req.method == "POST":
            assert json.loads(req.content)["member-id"]
            return httpx.Response(200, json={"polar-user-id": 482})
        if req.url.path == "/v3/users/482" and req.method == "DELETE":
            return httpx.Response(204)
        assert req.url.path == "/v3/users/continuous-heart-rate/2026-11-27"
        return httpx.Response(
            200,
            json={
                "date": "2026-11-27",
                "heart_rate_samples": [{"sample_time": "12:34:56", "heart_rate": 77}],
            },
        )

    mock_polar(monkeypatch, polar)
    state = start(client)
    assert callback(client, state).json()["provider_user_id"] == "482"
    assert client.get("/polar/source").json() == {"mode": "flow"}
    assert client.put("/polar/source").status_code == 409
    assert callback(client, state).status_code == 400
    data = {
        "event": "CONTINUOUS_HEART_RATE",
        "user_id": 482,
        "date": "2026-11-27",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "url": "https://unused.example/test",
    }
    assert sign_event(client, data, valid=False).status_code == 403
    assert store.next_polar_event() is None
    assert sign_event(client, data).status_code == 200
    restored = ConnectionStore(str(tmp_path / "links.json"))
    publisher.available = False
    assert await deliver_next(restored, PolarProvider(), publisher)
    assert restored.next_polar_event() is None  # persisted backoff
    event = next(iter(restored.get_connection("polar", "case-a")["events"].values()))
    assert event["attempts"] == 1 and "done" not in event
    event["next"] = 0
    publisher.available = True
    assert await deliver_next(restored, PolarProvider(), publisher)
    sample = publisher.payloads[0]["measurements"]["instantaneous"][0]
    assert sample["timestamp"] == "2026-11-27T11:34:56Z" and sample["value"] == 77
    assert sample["sourceRecordId"] and publisher.payloads[0]["participantId"] == "case-a"
    main.app.dependency_overrides[get_store] = lambda: restored
    assert sign_event(client, data).status_code == 200
    assert not await deliver_next(restored, PolarProvider(), publisher)
    assert client.delete("/connections/polar/case-a").status_code == 200
    assert client.get("/polar/source").json() == {"mode": "none"}
    assert sign_event(client, data).status_code == 200
    assert not await deliver_next(restored, PolarProvider(), publisher)


def test_refused_registration_fails_link(setup, monkeypatch):
    client, store, _ = setup

    def polar(req):
        if req.url.path == "/v2/oauth2/token":
            return httpx.Response(200, json={"access_token": "opaque", "x_user_id": 482})
        return httpx.Response(403)

    mock_polar(monkeypatch, polar)
    assert callback(client, start(client)).status_code == 502
    assert store.list_connections() == []


def test_unknown_owner_ping_and_case_isolation(setup):
    client, store, _ = setup
    assert sign_event(client, {"event": "PING"}).status_code == 200
    assert (
        sign_event(
            client,
            {
                "event": "EXERCISE",
                "user_id": 222,
                "entity_id": "entry",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        ).status_code
        == 200
    )
    assert store.next_polar_event() is None
    assert client.post("/sync/polar", json={"patient_id": "case-b"}).status_code == 403
    assert (
        client.post(
            "/sync/polar", json={"patient_id": "case-a", "credentials": {"mock_data": {}}}
        ).status_code
        == 400
    )
    assert client.post("/sync/polar", json={"patient_id": "case-a"}).status_code == 404
    store.save_connection("polar", "case-a", "482", "opaque")
    with pytest.raises(ValueError):
        store.save_connection("polar", "case-b", "482", "opaque2")
    with pytest.raises(ValueError):
        store.save_connection("polar", "case-a", "483", "opaque2")


@pytest.fixture
def flow_day():
    day = "2026-11-27"
    sleep = {
        "date": day,
        "sleep_start_time": "2026-11-26T23:00:00+01:00",
        "sleep_end_time": day + "T07:00:00+01:00",
        "deep_sleep": 4200,
        "light_sleep": 9000,
        "rem_sleep": 3000,
        "total_interruption_duration": 120,
        "sleep_score": 77,
    }
    responses = {
        "users/sleep/" + day: sleep,
        "users/continuous-heart-rate/" + day: {
            "date": day,
            "heart_rate_samples": [{"sample_time": "06:30:00", "heart_rate": 55}],
        },
        "users/nightly-recharge/" + day: {"hrv_samples": {"02:40": 38}, "breathing_samples": {"23:30": 12}},
        "users/biosensing/skintemperature": [
            {"sleep_date": day, "sleep_time_skin_temperature_celsius": 34.5}
        ],
        "users/activities/" + day: {
            "start_time": day + "T00:00:00",
            "end_time": day + "T23:59:59",
            "steps": 24,
            "distance_from_steps": 15,
            "active_calories": 11,
        },
        "exercises": [
            {
                "id": "session",
                "start_time": day + "T10:00:00",
                "start_time_utc_offset": 120,
                "duration": "PT10M",
                "calories": 120,
                "distance": 2000,
                "device_id": "unit",
                "heart_rate": {"average": 135, "maximum": 149},
            }
        ],
    }
    return day, responses


def test_import_selected_day_and_metrics(setup, monkeypatch, flow_day):
    client, store, pub = setup
    store.save_connection("polar", "case-a", "482", "opaque")
    day, responses = flow_day
    mock_polar(
        monkeypatch, lambda req: httpx.Response(200, json=responses[req.url.path.removeprefix("/v3/")])
    )
    res = client.post("/sync/polar", json={"polar_date": day, "patient_id": "case-a"})
    assert res.status_code == 200 and res.json()["published_to_kafka"]
    rows = [row for batch in pub.payloads for series in batch["measurements"].values() for row in series]
    assert len(rows) == 18
    assert all(row["sourceRecordId"] for row in rows)
    metrics = {row["type"]: row for row in rows}
    assert metrics["POLAR_WORKOUT_MAX_HR"]["timestamp"] == day + "T08:10:00Z"
    assert metrics["RESPIRATORY_RATE"]["timestamp"] == "2026-11-26T22:30:00Z"
    assert any(row["type"] == "ACTIVE_ENERGY_BURNED" and row.get("sourceDeviceId") == "unit" for row in rows)
    pub.available = False
    assert client.post("/sync/polar", json={"polar_date": day, "patient_id": "case-a"}).status_code == 503


def test_polar_calendar_day_uses_shared_history_and_rejects_changed_link(setup, monkeypatch):
    client, store, publisher = setup
    day = datetime.now(timezone.utc).date() - timedelta(days=2)
    conn = store.save_connection("polar", "case-a", "482", "opaque", device_timezone="Europe/Berlin")
    conn["linked_at"] = f"{day - timedelta(days=1)}T00:00:00+00:00"
    body = {"patient_id": "case-a", "polar_date": str(day), "days": 1}
    def readings(req):
        if "/continuous-heart-rate/" in req.url.path:
            return httpx.Response(200, json={"date": str(day), "heart_rate_samples": [{"sample_time": "06:30:00", "heart_rate": 55}]})
        return httpx.Response(404)
    handler = readings
    mock_polar(monkeypatch, lambda req: handler(req))
    watermark = conn["last_synced_at"]
    caps = client.get("/providers").json()["capabilities"]["polar"]
    assert caps["backfill_day_options"] == [7, 28] and not caps["pre_auth_history_allowed"]
    response = client.post("/sync/polar/history", json=body)
    assert response.status_code == 200 and response.json()["records_accepted"] == 1
    assert publisher.payloads[0]["participantId"] == "case-a"
    assert publisher.payloads[0]["sourcePlatform"] == "polar-flow"
    assert store.get_connection("polar", "case-a")["last_synced_at"] == watermark
    # The second request uses an adjacent window so it goes through the provider again.
    called = False
    def paused(req):
        nonlocal called
        if not called:
            store.pause_polar_link("case-a")
            called = True
        return readings(req)
    handler = paused
    previous_count = len(publisher.payloads)
    response = client.post("/sync/polar/history", json={"patient_id": "case-a", "days": 7})
    assert response.status_code == 409
    assert len(publisher.payloads) == previous_count


@pytest.mark.skipif(
    os.getenv("POLAR_TEST_STACK") != "1", reason="Requires isolated Kafka, Telegraf and InfluxDB"
)
@pytest.mark.parametrize("source", ["day-api", "shared-history", "webhook"])
def test_cloud_day_through_mapper_and_influx(setup, monkeypatch, flow_day, tmp_path, source):
    from app.kafka_publisher import CloudKafkaPublisher

    client, store, _ = setup
    patient = "polar-fixture-" + uuid4().hex
    main.app.dependency_overrides[verify_case_verification_token] = lambda: {"patientId": patient}
    conn = store.save_connection("polar", patient, "482", "fixture")
    conn["linked_at"] = "2026-11-24T00:00:00+00:00"
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:59092")
    get_settings.cache_clear()
    publisher = CloudKafkaPublisher()
    main.app.dependency_overrides[get_publisher] = lambda: publisher
    day, responses = flow_day
    mapper = Path(__file__).resolve().parents[2] / "fhir-mapper-validator"
    jar = mapper / "target/mapper-validator-1.0-SNAPSHOT-shaded.jar"
    assert jar.is_file()
    env = dict(
        os.environ,
        INGEST_SIGNING_KEY=base64.b64encode(os.urandom(32)).decode(),
        KAFKA_BROKER_ENV_VAR="127.0.0.1:59092",
        APP_ID=patient,
        MAPPING_YAML_PATH=str(mapper / "config/mapping.yaml"),
        VALIDATION_FREQUENCY="1",
    )
    with (tmp_path / "mapper.log").open("w") as log:
        process = subprocess.Popen(
            ["java", "-Xmx1024m", "-jar", str(jar)], cwd=mapper, env=env, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            def reply(req):
                path = req.url.path.removeprefix("/v3/")
                if path == "exercises/session":
                    return httpx.Response(200, json=responses["exercises"][0])
                if path.endswith("skintemperature") and req.url.params.get("from") != day:
                    return httpx.Response(204)
                if path not in responses:
                    return httpx.Response(404)
                return httpx.Response(200, json=responses[path])
            mock_polar(monkeypatch, reply)
            for attempt in range(2):
                if source == "webhook":
                    for event in ["EXERCISE", *DAILY_EVENTS]:
                        notification = {"event": event, "user_id": 482, "timestamp": day + "T23:59:59Z"}
                        if event == "EXERCISE":
                            notification["entity_id"] = "session"
                        else:
                            notification["date"] = day
                        assert sign_event(client, notification).status_code == 200
                        assert asyncio.run(deliver_next(store, PolarProvider(), publisher)) == (attempt == 0)
                    assert all("done" in item for item in conn["events"].values())
                elif source == "shared-history":
                    result = client.post("/sync/polar/history", json={
                        "patient_id": patient, "start_time": "2026-11-26T00:00:00Z", "end_time": "2026-11-28T00:00:00Z",
                    })
                    assert result.status_code == 200
                    assert result.json()["status"] == ("synced" if attempt == 0 else "skipped")
                    if attempt == 0:
                        assert result.json()["records_accepted"] == 18
                else:
                    result = client.post("/sync/polar", json={"polar_date": day, "patient_id": patient})
                    assert result.status_code == 200 and result.json()["published_to_kafka"]
            query = (
                'from(bucket:"ingestion_test") |> range(start:2026-11-26T00:00:00Z,stop:2026-11-28T00:00:00Z)'
                + f' |> filter(fn:(r) => r["device-id"] == "{patient}" and r._field == "value")'
                + ' |> group() |> keep(columns:["_measurement","_time","_value"])'
            )
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                assert process.poll() is None
                response = httpx.post(
                    "http://127.0.0.1:18199/api/v2/query?org=wearables_test",
                    headers={"Authorization": "Token " + os.environ["INGEST_TEST_INFLUX_TOKEN"]},
                    json={"query": query, "type": "flux"},
                )
                response.raise_for_status()
                rows = list(csv.DictReader(io.StringIO(response.text.strip())))
                if len(rows) >= 18:
                    break
                time.sleep(1)
            assert len(rows) == 18, rows
            pulse = next(row for row in rows if row["_measurement"] == "heart-rate")
            assert float(pulse["_value"]) == 55 and pulse["_time"].startswith("2026-11-27T05:30:00")
            root = mapper.parents[2]
            dashboard = json.loads(
                (root / "observability/dashboards/standard-dash-2026-04-11.json").read_text()
            )
            panel = next(p for p in dashboard["panels"] if p["title"] == "Stored readings")
            query = (
                panel["targets"][0]["query"]
                .replace("$deviceId", patient)
                .replace("$sourceKey", ".*")
                .replace("$timeFilter", "time >= '2026-11-26' AND time < '2026-11-28'")
            )
            chart = httpx.get(
                "http://127.0.0.1:18199/query",
                params={"db": "ingestion_test", "q": query},
                headers={"Authorization": "Token " + os.environ["INGEST_TEST_INFLUX_TOKEN"]},
            )
            chart.raise_for_status()
            series = chart.json()["results"][0]["series"]
            assert sum(len(item["values"]) for item in series) == 18
        finally:
            process.terminate()
            process.wait(timeout=30)


def test_polar_upstream_disconnect_failure_stops_local_import(setup, monkeypatch):
    client, store, _ = setup
    store.save_connection("polar", "case-a", "482", "fixture")
    mock_polar(monkeypatch, lambda req: httpx.Response(503))
    assert client.delete("/connections/polar/case-a").status_code == 502
    assert client.get("/polar/source").json() == {"mode": "disconnecting"}
    assert client.put("/polar/source").status_code == 409
    event = {
        "event": "EXERCISE",
        "entity_id": "fixture",
        "user_id": 482,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    assert sign_event(client, event).status_code == 200
    assert store.next_polar_event() is None
    assert client.post("/sync/polar", json={"patient_id": "case-a"}).status_code == 404
