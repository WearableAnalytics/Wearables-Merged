from datetime import datetime, timezone
import httpx
import pytest

from app.config import get_settings
from app.providers import get_provider_aliases
from app.providers.google_health import GoogleHealthProvider


@pytest.mark.asyncio
async def test_google_health_provider_validate_credentials():
    provider = GoogleHealthProvider()
    assert await provider.validate_credentials({"access_token": "ya29.a0AfH6SMD_real_oauth_token_1849"}) is True
    assert await provider.validate_credentials({"token": "ya29.bearer_live_token"}) is True
    assert await provider.validate_credentials({"token": ""}) is False
    assert await provider.validate_credentials({}) is False


def test_google_health_authorization_url_generation(monkeypatch):
    monkeypatch.setenv("GOOGLE_HEALTH_CLIENT_ID", "4820194820-apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_HEALTH_CLIENT_SECRET", "GOCSPX-real_secret_key_8492")
    get_settings.cache_clear()

    provider = GoogleHealthProvider()
    assert provider.base_url == "https://health.googleapis.com"
    url = provider.build_authorization_url(
        state="st_google_7491",
        code_challenge="pkce_code_challenge_xyz",
        redirect_uri="https://wearables.charite.de/cloud/callback",
    )

    assert "accounts.google.com/o/oauth2/v2/auth" in url
    assert "client_id=4820194820-apps.googleusercontent.com" in url
    assert "googlehealth.activity_and_fitness.readonly" in url
    assert "googlehealth.health_metrics_and_measurements.readonly" in url
    assert "googlehealth.sleep.readonly" in url
    assert "state=st_google_7491" in url
    assert "code_challenge=pkce_code_challenge_xyz" in url
    assert "code_challenge_method=S256" in url


@pytest.mark.asyncio
async def test_google_health_provider_parses_sleep_and_stages():
    provider = GoogleHealthProvider()

    mock_bundle = {
        "sleep": {
            "dataPoints": [
                {
                    "name": "users/me/dataTypes/sleep/dataPoints/sleep_748291",
                    "dataSource": {
                        "platform": "FITBIT",
                        "device": {"displayName": "Pixel Watch 3"},
                    },
                    "sleep": {
                        "interval": {
                            "startTime": "2026-12-07T22:00:00Z",
                            "endTime": "2026-12-08T06:00:00Z",
                        },
                        "summary": {"minutesAsleep": 440},
                        "metadata": {"efficiency": 88},
                        "stages": [
                            {"type": "LIGHT", "startTime": "2026-12-07T22:00:00Z", "endTime": "2026-12-08T02:00:00Z"},
                            {"type": "DEEP", "startTime": "2026-12-08T02:00:00Z", "endTime": "2026-12-08T03:30:00Z"},
                            {"type": "REM", "startTime": "2026-12-08T03:30:00Z", "endTime": "2026-12-08T05:20:00Z"},
                            {"type": "AWAKE", "startTime": "2026-12-08T05:20:00Z", "endTime": "2026-12-08T06:00:00Z"},
                        ],
                    },
                }
            ]
        }
    }

    payload = await provider.fetch_telemetry(
        patient_id="pat-gh-charite-831",
        credentials={"token": "dummy", "mock_data": mock_bundle},
    )

    assert payload.participantId == "pat-gh-charite-831"
    assert payload.deviceInfo.platform == "GoogleHealth"
    assert payload.sourcePlatform == "google-health"

    sleep_durations = [m for m in payload.measurements.duration if m.type == "SLEEP"]
    assert len(sleep_durations) == 1
    assert sleep_durations[0].durationMinutes == 440.0
    assert sleep_durations[0].sourceDeviceId == "Pixel Watch 3"

    sleep_scores = [m for m in payload.measurements.instantaneous if m.type == "SLEEP_SCORE"]
    assert len(sleep_scores) == 1
    assert sleep_scores[0].value == 88.0

    assert [m.durationMinutes for m in payload.measurements.duration if m.type == "SLEEP_LIGHT"] == [240.0]
    assert [m.durationMinutes for m in payload.measurements.duration if m.type == "SLEEP_DEEP"] == [90.0]
    assert [m.durationMinutes for m in payload.measurements.duration if m.type == "SLEEP_REM"] == [110.0]
    assert [m.durationMinutes for m in payload.measurements.duration if m.type == "SLEEP_AWAKE"] == [40.0]


@pytest.mark.asyncio
async def test_google_health_provider_parses_v4_247_and_exercise():
    provider = GoogleHealthProvider()

    mock_bundle = {
        "steps": {
            "dataPoints": [
                {
                    "steps": {
                        "count": 1250,
                        "interval": {
                            "startTime": "2026-12-08T10:00:00Z",
                            "endTime": "2026-12-08T10:15:00Z",
                        },
                    }
                }
            ]
        },
        "distance": {
            "dataPoints": [
                {
                    "distance": {
                        "millimeters": 950000,
                        "interval": {
                            "startTime": "2026-12-08T10:00:00Z",
                            "endTime": "2026-12-08T10:15:00Z",
                        },
                    }
                }
            ]
        },
        "heart_rate": {
            "dataPoints": [
                {
                    "dataSource": {"device": {"displayName": "Fitbit Charge 6"}},
                    "heartRate": {"beatsPerMinute": 64, "sampleTime": {"physicalTime": "2026-12-08T10:05:00Z"}},
                },
                {
                    "heartRate": {"beatsPerMinute": 71, "sampleTime": {"physicalTime": "2026-12-08T10:10:00Z"}},
                },
            ]
        },
        "exercise": {
            "dataPoints": [
                {
                    "dataSource": {"device": {"displayName": "Fitbit Charge 6"}},
                    "exercise": {
                        "exerciseType": "BIKING",
                        "interval": {
                            "startTime": "2026-12-08T12:00:00Z",
                            "endTime": "2026-12-08T12:45:00Z",
                        },
                        "metricsSummary": {
                            "caloriesKcal": 387.0,
                            "distanceMillimeters": 5420800,
                            "averageHeartRateBeatsPerMinute": 151,
                        },
                    },
                }
            ]
        },
    }

    payload = await provider.fetch_telemetry(
        patient_id="pat-gh-charite-832",
        credentials={"token": "dummy", "mock_data": mock_bundle},
    )

    assert payload.participantId == "pat-gh-charite-832"

    steps = [m for m in payload.measurements.cumulative if m.type == "STEPS"]
    assert len(steps) == 1
    assert steps[0].value == 1250.0

    hrs = [m for m in payload.measurements.instantaneous if m.type == "HEART_RATE"]
    assert [m.value for m in hrs] == [64.0, 71.0, 151.0]
    assert hrs[0].sourceDeviceId == "Fitbit Charge 6"

    work_dur = [m for m in payload.measurements.duration if m.type == "EXERCISE_TIME"]
    assert len(work_dur) == 1
    assert work_dur[0].durationMinutes == 45.0
    assert work_dur[0].metadata.get("sport") == "BIKING"

    dist = [m for m in payload.measurements.cumulative if m.type == "DISTANCE_WALKING_RUNNING"]
    assert [m.value for m in dist] == [950.0, 5420.8]

    cal = [m for m in payload.measurements.cumulative if m.type == "ACTIVE_ENERGY_BURNED"]
    assert [m.value for m in cal] == [387.0]


def test_google_health_webhook_extracts_and_merges_notify_targets():
    provider = GoogleHealthProvider()
    payload = [
        {
            "data": {
                "healthUserId": "gh-user-1",
                "operation": "UPSERT",
                "dataType": "steps",
                "intervals": [
                    {
                        "physicalTimeInterval": {
                            "startTime": "2026-12-08T10:00:00Z",
                            "endTime": "2026-12-08T10:15:00Z",
                        }
                    }
                ],
            }
        },
        {
            "data": {
                "healthUserId": "gh-user-1",
                "operation": "UPSERT",
                "dataType": "heart-rate",
                "intervals": [
                    {
                        "physicalTimeInterval": {
                            "startTime": "2026-12-08T09:50:00Z",
                            "endTime": "2026-12-08T10:30:00Z",
                        }
                    }
                ],
            }
        },
        {
            "data": {
                "healthUserId": "gh-user-2",
                "operation": "DELETE",
                "dataType": "sleep",
                "intervals": [],
            }
        },
    ]

    targets = provider.extract_webhook_pull_targets(payload)
    assert len(targets) == 1
    assert targets[0].provider_user_id == "gh-user-1"
    assert targets[0].data_types == ["steps", "heart-rate"]
    assert targets[0].start_time == datetime(2026, 12, 8, 9, 50, 0, tzinfo=timezone.utc)
    assert targets[0].end_time == datetime(2026, 12, 8, 10, 30, 1, tzinfo=timezone.utc)


def test_google_health_webhook_verification_handshake(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from app.main import app
    from app.outbox import OutboxQueue, get_outbox
    from app.storage import ConnectionStore, get_store

    monkeypatch.setenv("INTERNAL_PORT", "0")
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.delenv("GOOGLE_HEALTH_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("GOOGLE_WEBHOOK_SECRET", raising=False)
    get_settings.cache_clear()

    store = ConnectionStore(storage_path=str(tmp_path / "connections.json"))
    outbox = OutboxQueue(outbox_dir=str(tmp_path / "outbox"))
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_outbox] = lambda: outbox
    try:
        with TestClient(app) as client:
            unconfigured = client.post("/webhooks/google_health", json={"type": "verification"})
            assert unconfigured.status_code == 401

            monkeypatch.setenv("GOOGLE_HEALTH_WEBHOOK_SECRET", "gh-webhook-secret-99")
            get_settings.cache_clear()

            no_auth = client.post("/webhooks/google_health", json={"type": "verification"})
            assert no_auth.status_code == 401

            wrong_auth = client.post(
                "/webhooks/google_health",
                headers={"Authorization": "Bearer wrong-secret"},
                json={"type": "verification"},
            )
            assert wrong_auth.status_code == 401

            valid = client.post(
                "/webhooks/google_health",
                headers={"Authorization": "Bearer gh-webhook-secret-99"},
                json={"type": "verification"},
            )
            assert valid.status_code == 200
            assert valid.json() == {"status": "verified"}
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_google_health_webhook_unit_headers_handshake_and_aliases(monkeypatch):
    assert set(get_provider_aliases("google_health")) == {"google_health", "fitbit"}
    assert set(get_provider_aliases("fitbit")) == {"google_health", "fitbit"}

    provider = GoogleHealthProvider()
    monkeypatch.delenv("GOOGLE_HEALTH_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("GOOGLE_WEBHOOK_SECRET", raising=False)
    get_settings.cache_clear()

    with pytest.raises(PermissionError):
        provider.verify_webhook_headers({"Authorization": "Bearer anything"})

    monkeypatch.setenv("GOOGLE_HEALTH_WEBHOOK_SECRET", "unit-secret-123")
    get_settings.cache_clear()

    provider.verify_webhook_headers({"Authorization": "Bearer unit-secret-123"})
    with pytest.raises(PermissionError):
        provider.verify_webhook_headers({"Authorization": "Bearer wrong"})

    assert provider.handle_webhook_handshake({"type": "verification"}, {}, {}) == {"status": "verified"}
    assert provider.handle_webhook_handshake({"type": "other"}, {}, {}) is None


@pytest.mark.asyncio
async def test_google_health_fetch_webhook_telemetry_filters_data_types(monkeypatch):
    provider = GoogleHealthProvider()
    requested_paths = []

    class _FakeResponse:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.text = ""

        def json(self):
            return self._body

        def raise_for_status(self):
            req = httpx.Request("GET", "https://health.googleapis.com/v4/test")
            raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self.status_code, request=req))

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            requested_paths.append(url)
            if "/dataTypes/steps/" in url:
                return _FakeResponse(
                    200,
                    {
                        "dataPoints": [
                            {
                                "steps": {
                                    "count": 310,
                                    "interval": {
                                        "startTime": "2026-12-08T10:00:00Z",
                                        "endTime": "2026-12-08T10:05:00Z",
                                    },
                                }
                            }
                        ]
                    },
                )
            return _FakeResponse(200, {"dataPoints": []})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    targets = provider.extract_webhook_pull_targets(
        [
            {
                "data": {
                    "healthUserId": "u-1",
                    "operation": "UPSERT",
                    "dataType": "steps",
                    "intervals": [
                        {
                            "physicalTimeInterval": {
                                "startTime": "2026-12-08T10:00:00Z",
                                "endTime": "2026-12-08T10:05:00Z",
                            }
                        }
                    ],
                }
            }
        ]
    )
    payload = await provider.fetch_webhook_telemetry(
        patient_id="pat-scoped-1",
        credentials={"access_token": "tok-1"},
        target=targets[0],
    )
    assert len(requested_paths) == 1
    assert "/dataTypes/steps/dataPoints" in requested_paths[0]
    assert [m.value for m in payload.measurements.cumulative if m.type == "STEPS"] == [310.0]


def test_google_health_notify_webhook_triggers_scoped_pull_via_fitbit_alias(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from app.kafka_publisher import get_publisher
    from app.main import app
    from app.outbox import OutboxQueue, get_outbox
    from app.storage import ConnectionStore, get_store

    monkeypatch.setenv("INTERNAL_PORT", "0")
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setenv("GOOGLE_HEALTH_WEBHOOK_SECRET", "gh-webhook-secret-99")
    get_settings.cache_clear()

    store = ConnectionStore(storage_path=str(tmp_path / "connections.json"))
    outbox = OutboxQueue(outbox_dir=str(tmp_path / "outbox"))
    store.save_connection(
        provider="fitbit",
        patient_id="pat-gh-webhook-1",
        provider_user_id="gh-user-777",
        access_token="access-gh-valid",
        refresh_token="refresh-gh-valid",
        expires_in=7200,
    )

    published_batches = []
    captured_calls = []

    class _RecordingPublisher:
        def publish_payload(self, payload, flush_timeout=5.0):
            published_batches.append(payload)
            return True

    original_fetch = GoogleHealthProvider.fetch_telemetry

    async def _fake_fetch_telemetry(self, patient_id, credentials, start_time=None, end_time=None, data_types=None):
        captured_calls.append(
            {
                "patient_id": patient_id,
                "token": credentials.get("access_token"),
                "start_time": start_time,
                "end_time": end_time,
                "data_types": data_types,
            }
        )
        return await original_fetch(
            self,
            patient_id=patient_id,
            credentials={
                "mock_data": {
                    "steps": {
                        "dataPoints": [
                            {
                                "steps": {
                                    "count": 420,
                                    "interval": {
                                        "startTime": "2026-12-08T10:00:00Z",
                                        "endTime": "2026-12-08T10:10:00Z",
                                    },
                                }
                            }
                        ]
                    }
                }
            },
            start_time=start_time,
            end_time=end_time,
            data_types=data_types,
        )

    monkeypatch.setattr(GoogleHealthProvider, "fetch_telemetry", _fake_fetch_telemetry)
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_outbox] = lambda: outbox
    app.dependency_overrides[get_publisher] = lambda: _RecordingPublisher()
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/webhooks/google_health",
                headers={"Authorization": "Bearer gh-webhook-secret-99"},
                json=[
                    {
                        "data": {
                            "healthUserId": "gh-user-777",
                            "operation": "UPSERT",
                            "dataType": "steps",
                            "intervals": [
                                {
                                    "physicalTimeInterval": {
                                        "startTime": "2026-12-08T10:00:00Z",
                                        "endTime": "2026-12-08T10:10:00Z",
                                    }
                                }
                            ],
                        }
                    }
                ],
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "accepted"
        assert body["queued_pull_targets"] == 1

        assert len(captured_calls) == 1
        assert captured_calls[0]["patient_id"] == "pat-gh-webhook-1"
        assert captured_calls[0]["token"] == "access-gh-valid"
        assert captured_calls[0]["data_types"] == ["steps"]
        assert captured_calls[0]["start_time"] == datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        assert captured_calls[0]["end_time"] == datetime(2026, 12, 8, 10, 10, 1, tzinfo=timezone.utc)

        assert len(published_batches) == 1
        assert published_batches[0]["participantId"] == "pat-gh-webhook-1"
        steps = published_batches[0]["measurements"]["cumulative"]
        assert len(steps) == 1
        assert steps[0]["type"] == "STEPS"
        assert steps[0]["value"] == 420.0
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_google_health_webhook_unit_headers_handshake_and_aliases(monkeypatch):
    assert set(get_provider_aliases("google_health")) == {"google_health", "fitbit"}
    assert set(get_provider_aliases("fitbit")) == {"google_health", "fitbit"}

    provider = GoogleHealthProvider()
    monkeypatch.delenv("GOOGLE_HEALTH_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("GOOGLE_WEBHOOK_SECRET", raising=False)
    get_settings.cache_clear()

    with pytest.raises(PermissionError):
        provider.verify_webhook_headers({"Authorization": "Bearer anything"})

    monkeypatch.setenv("GOOGLE_HEALTH_WEBHOOK_SECRET", "unit-secret-123")
    get_settings.cache_clear()

    provider.verify_webhook_headers({"Authorization": "Bearer unit-secret-123"})
    with pytest.raises(PermissionError):
        provider.verify_webhook_headers({"Authorization": "Bearer wrong"})

    assert provider.handle_webhook_handshake({"type": "verification"}, {}, {}) == {"status": "verified"}
    assert provider.handle_webhook_handshake({"type": "other"}, {}, {}) is None


@pytest.mark.asyncio
async def test_google_health_fetch_webhook_telemetry_filters_data_types(monkeypatch):
    provider = GoogleHealthProvider()
    requested_paths = []

    class _FakeResponse:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.text = ""

        def json(self):
            return self._body

        def raise_for_status(self):
            req = httpx.Request("GET", "https://health.googleapis.com/v4/test")
            raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self.status_code, request=req))

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            requested_paths.append(url)
            if "/dataTypes/steps/" in url:
                return _FakeResponse(
                    200,
                    {
                        "dataPoints": [
                            {
                                "steps": {
                                    "count": 310,
                                    "interval": {
                                        "startTime": "2026-12-08T10:00:00Z",
                                        "endTime": "2026-12-08T10:05:00Z",
                                    },
                                }
                            }
                        ]
                    },
                )
            return _FakeResponse(200, {"dataPoints": []})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    targets = provider.extract_webhook_pull_targets(
        [
            {
                "data": {
                    "healthUserId": "u-1",
                    "operation": "UPSERT",
                    "dataType": "steps",
                    "intervals": [
                        {
                            "physicalTimeInterval": {
                                "startTime": "2026-12-08T10:00:00Z",
                                "endTime": "2026-12-08T10:05:00Z",
                            }
                        }
                    ],
                }
            }
        ]
    )
    payload = await provider.fetch_webhook_telemetry(
        patient_id="pat-scoped-1",
        credentials={"access_token": "tok-1"},
        target=targets[0],
    )
    assert len(requested_paths) == 1
    assert "/dataTypes/steps/dataPoints" in requested_paths[0]
    assert [m.value for m in payload.measurements.cumulative if m.type == "STEPS"] == [310.0]


def test_oauth_callback_persists_google_health_user_id_from_user_info(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from app.main import app, get_store, get_outbox, verify_case_verification_token
    from app.storage import ConnectionStore
    from app.outbox import OutboxQueue

    monkeypatch.setenv("GOOGLE_HEALTH_CLIENT_ID", "gh-client")
    monkeypatch.setenv("GOOGLE_HEALTH_CLIENT_SECRET", "gh-secret")
    get_settings.cache_clear()

    store = ConnectionStore(storage_path=str(tmp_path / "connections.json"))
    outbox = OutboxQueue(outbox_dir=str(tmp_path / "outbox"))
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_outbox] = lambda: outbox
    app.dependency_overrides[verify_case_verification_token] = lambda: {"patientId": "pat-real-123"}

    async def fake_exchange(self, *, code, code_verifier, redirect_uri):
        return {"access_token": "tok-gh", "refresh_token": "ref-gh", "expires_in": 3600}

    async def fake_user_info(self, access_token):
        return {"userId": "742292026503280468", "email": "user@example.com", "permissions": ["steps"]}

    monkeypatch.setattr(GoogleHealthProvider, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(GoogleHealthProvider, "fetch_user_info", fake_user_info)

    try:
        with TestClient(app) as client:
            start = client.post(
                "/auth/google_health/login",
                json={"redirect_uri": "https://app.example.com/callback"},
            )
            assert start.status_code == 200
            state = start.json()["state"]

            cb = client.get(
                "/auth/google_health/callback",
                params={"code": "auth-code-1", "state": state, "format": "json"},
            )
            assert cb.status_code == 200

        conn = store.get_connection_by_provider_user_id("google_health", "742292026503280468")
        assert conn is not None
        assert conn["patient_id"] == "pat-real-123"
        assert conn["provider_user_id"] == "742292026503280468"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_google_health_parses_protobuf_int64_string_values():
    provider = GoogleHealthProvider()
    inst, cum, dur = provider._parse_google_health_bundle(
        {
            "steps": [
                {
                    "steps": {
                        "interval": {
                            "startTime": "2026-12-11T13:04:55.992Z",
                            "endTime": "2026-12-11T13:04:57.992Z",
                        },
                        "count": "42",
                    }
                }
            ],
            "distance": [
                {
                    "distance": {
                        "interval": {
                            "startTime": "2026-12-11T13:04:55.992Z",
                            "endTime": "2026-12-11T13:04:57.992Z",
                        },
                        "millimeters": "1500",
                    }
                }
            ],
            "heart_rate": [
                {
                    "heartRate": {
                        "sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"},
                        "beatsPerMinute": "62",
                    }
                }
            ],
            "daily_resting_heart_rate": [
                {"dailyRestingHeartRate": {"date": {"year": 2026, "month": 12, "day": 11}, "beatsPerMinute": "58"}}
            ],
            "floors": [
                {
                    "floors": {
                        "interval": {
                            "startTime": "2026-12-11T13:04:55.992Z",
                            "endTime": "2026-12-11T13:05:55.992Z",
                        },
                        "count": "3",
                    }
                }
            ],
            "weight": [
                {"weight": {"sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"}, "weightGrams": "75200"}}
            ],
            "body_fat": [
                {"bodyFat": {"sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"}, "percentage": 18.5}}
            ],
            "vo2_max": [
                {"vo2Max": {"sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"}, "vo2Max": 49.2}}
            ],
            "blood_glucose": [
                {
                    "bloodGlucose": {
                        "sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"},
                        "bloodGlucoseMilligramsPerDeciliter": 95.5,
                    }
                }
            ],
            "core_body_temperature": [
                {
                    "coreBodyTemperature": {
                        "sampleTime": {"physicalTime": "2026-12-11T11:06:00Z"},
                        "temperatureCelsius": 36.8,
                    }
                }
            ],
        }
    )
    assert [m.value for m in cum if m.type == "STEPS"] == [42.0]
    assert [m.value for m in cum if m.type == "DISTANCE_WALKING_RUNNING"] == [1.5]
    assert [m.value for m in cum if m.type == "FLIGHTS_CLIMBED"] == [3.0]
    assert [m.value for m in inst if m.type == "HEART_RATE"] == [62.0]
    assert [m.value for m in inst if m.type == "RESTING_HEART_RATE"] == [58.0]
    assert [m.value for m in inst if m.type == "WEIGHT"] == [75.2]
    assert [m.value for m in inst if m.type == "BODY_FAT_PERCENTAGE"] == [18.5]
    assert [m.value for m in inst if m.type == "VO2_MAX"] == [49.2]
    assert [m.value for m in inst if m.type == "BLOOD_GLUCOSE"] == [95.5]
    assert [m.value for m in inst if m.type == "BODY_TEMPERATURE"] == [36.8]
    assert dur == []
