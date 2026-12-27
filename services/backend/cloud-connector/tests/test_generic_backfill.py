import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from authlib.jose import JsonWebToken
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app, get_outbox, get_publisher, get_store, run_periodic_sync_once
from app.models import BatchInfo, DeviceInfo, IngestPayload, InstantaneousMeasurement, Measurements
from app.outbox import OutboxQueue
from app.storage import ConnectionStore

JWT_SECRET = "test-generic-backfill-secret-key"


def _make_jwt(patient_id: str) -> str:
    now = int(time.time())
    jwt = JsonWebToken(["HS256"])
    return jwt.encode(
        {"alg": "HS256"},
        {
            "iss": "wearables-bff",
            "sub": "case-1",
            "caseId": "case-1",
            "patientId": patient_id,
            "type": "case-verification",
            "iat": now,
            "exp": now + 3600,
        },
        JWT_SECRET,
    ).decode("utf-8")


def _sample_payload(provider: str, patient_id: str, ts: datetime) -> IngestPayload:
    return IngestPayload(
        deviceInfo=DeviceInfo(platform=provider, deviceId=f"{provider}-1"),
        batchInfo=BatchInfo(collectionStart=ts - timedelta(hours=1), collectionEnd=ts),
        measurements=Measurements(
            instantaneous=[
                InstantaneousMeasurement(
                    type="HEART_RATE",
                    value=62.0,
                    unit="bpm",
                    timestamp=ts,
                )
            ]
        ),
        sourceName=provider,
        participantId=patient_id,
        timestamp=ts,
    )


@pytest.fixture
def isolated_app(tmp_path, monkeypatch):
    monkeypatch.setenv("POLAR_CLIENT_ID", "fixture")
    monkeypatch.setenv("POLAR_CLIENT_SECRET", "fixture")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("JWT_ISSUER", "wearables-bff")
    monkeypatch.setenv("GARMIN_BACKFILL_ENABLED", "false")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_ENABLED", "false")
    get_settings.cache_clear()

    store = ConnectionStore(storage_path=str(tmp_path / "connections.json"))
    outbox = OutboxQueue(outbox_dir=str(tmp_path / "outbox"))
    publisher = MagicMock()
    publisher.publish_batch.return_value = 1
    publisher.publish_payload.return_value = True

    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_outbox] = lambda: outbox
    app.dependency_overrides[get_publisher] = lambda: publisher
    try:
        with TestClient(app) as client:
            yield client, store, outbox, publisher
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_providers_endpoint_exposes_dynamic_backfill_limits(isolated_app):
    client, _, _, _ = isolated_app
    resp = client.get("/providers")
    assert resp.status_code == 200
    caps = resp.json()["capabilities"]

    # Polar at 28 days and has no pre auth history
    assert caps["polar"]["supports_historical_backfill"] is True
    assert caps["polar"]["backfill_enabled"] is True
    assert caps["polar"]["max_backfill_days"] == 28
    assert caps["polar"]["backfill_day_options"] == [7, 28]
    assert caps["polar"]["pre_auth_history_allowed"] is False
    assert caps["polar"]["requires_historical_permission"] is False

    # Oura , Google Health, Whoop,  Withings support 90 day REST pull backfill
    for name in ("oura", "google_health", "fitbit", "whoop", "withings"):
        assert caps[name]["supports_historical_backfill"] is True
        assert caps[name]["backfill_enabled"] is True
        assert caps[name]["backfill_mode"] == "pull"
        assert caps[name]["max_backfill_days"] == 90
        assert caps[name]["backfill_day_options"] == [7, 30, 90]
        assert caps[name]["pre_auth_history_allowed"] is True
        assert caps[name]["requires_historical_permission"] is False

    # Garmin webhooks, enabled by GARMIN_BACKFILL_ENABLED, requires permission
    assert caps["garmin"]["backfill_mode"] == "webhook"
    assert caps["garmin"]["backfill_enabled"] is False
    assert caps["garmin"]["max_backfill_days"] == 90
    assert caps["garmin"]["requires_historical_permission"] is True


def test_generic_rest_backfill_clamps_to_provider_max_days_and_publishes(isolated_app):
    client, store, _, publisher = isolated_app
    patient_id = "patient-polar-1"
    linked_at = datetime.now(timezone.utc) - timedelta(days=45)
    store.save_connection(
        provider="polar",
        patient_id=patient_id,
        provider_user_id="polar-uid-1",
        access_token="polar-token",
    )
    store._connections["polar:" + patient_id]["linked_at"] = linked_at.isoformat()

    calls = []

    async def _fake_fetch(patient_id, credentials, start_time=None, end_time=None):
        calls.append((start_time, end_time))
        return _sample_payload("polar", patient_id, end_time or datetime.now(timezone.utc))

    with patch("app.providers.polar.PolarProvider.fetch_telemetry", new=AsyncMock(side_effect=_fake_fetch)):
        resp = client.post(
            "/sync/polar/history",
            headers={"Authorization": f"Bearer {_make_jwt(patient_id)}"},
            json={"patient_id": patient_id, "days": 90},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "synced"
    assert body["triggered"] == ["telemetry"]
    # Requested 90 days must be clamped to Polars 28-day max_backfill_days
    start_dt = datetime.fromisoformat(body["start_time"])
    end_dt = datetime.fromisoformat(body["end_time"])
    assert (end_dt - start_dt).total_seconds() <= 28 * 86400 + 5
    assert len(calls) >= 4  # 28 days in 7 day chunks => 4 chunks
    assert publisher.publish_batch.called


@pytest.mark.asyncio
async def test_periodic_sync_recovers_server_downtime_gap(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_OVERLAP_MINUTES", "0")
    get_settings.cache_clear()

    store = ConnectionStore(storage_path=str(tmp_path / "connections.json"))
    outbox = OutboxQueue(outbox_dir=str(tmp_path / "outbox"))
    publisher = MagicMock()
    publisher.publish_batch.return_value = 1

    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    outage_start = now - timedelta(days=3)

    store.save_connection(
        provider="oura",
        patient_id="patient-oura-1",
        provider_user_id="oura-uid-1",
        access_token="oura-token",
    )
    store.update_last_synced_at("oura", "patient-oura-1", outage_start)

    # Garmin should be skipped by REST sync
    store.save_connection(
        provider="garmin",
        patient_id="patient-garmin-1",
        provider_user_id="garmin-uid-1",
        access_token="garmin-token",
    )

    fetched_ranges = []

    async def _fake_oura_fetch(patient_id, credentials, start_time=None, end_time=None):
        fetched_ranges.append((start_time, end_time))
        return _sample_payload("oura", patient_id, end_time)

    with patch("app.providers.oura.OuraProvider.fetch_telemetry", new=AsyncMock(side_effect=_fake_oura_fetch)):
        stats = await run_periodic_sync_once(
            store=store, publisher=publisher, outbox=outbox, now=now
        )

    assert stats == {"synced": 1, "skipped": 1, "failed": 0}
    assert len(fetched_ranges) == 1
    assert fetched_ranges[0] == (outage_start, now)
    assert store.get_connection("oura", "patient-oura-1")["last_synced_at"] == now.isoformat()
    get_settings.cache_clear()


def test_sync_preferences_persisted_and_returned_with_connections(isolated_app):
    client, _, _, _ = isolated_app
    patient_id = "patient-prefs-1"
    headers = {"Authorization": f"Bearer {_make_jwt(patient_id)}"}

    # First GET /connections returns empty preferences dict
    r0 = client.get("/connections", headers=headers)
    assert r0.status_code == 200
    assert r0.json()["preferences"] == {}

    # Update local_health_sync_enabled -> false (Cloud only)
    r1 = client.put(
        "/connections/preferences",
        headers=headers,
        json={"local_health_sync_enabled": False},
    )
    assert r1.status_code == 200
    assert r1.json()["preferences"]["local_health_sync_enabled"] is False

    # Subsequent GET /connections returns saved preference
    r2 = client.get("/connections", headers=headers)
    assert r2.status_code == 200
    assert r2.json()["preferences"]["local_health_sync_enabled"] is False


@pytest.mark.asyncio
async def test_periodic_sync_gap_fill_and_reconcile(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.config import get_settings
    from app.main import run_periodic_sync_once
    from app.storage import ConnectionStore

    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_OVERLAP_MINUTES", "15")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_GAP_FILL_THRESHOLD_MINUTES", "30")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_RECONCILE_INTERVAL_HOURS", "12")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_RECONCILE_LOOKBACK_DAYS", "7")
    get_settings.cache_clear()

    try:
        store = ConnectionStore(str(tmp_path / "conn.json"))
        now = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)
        last_data = now - timedelta(hours=6)
        last_synced = now - timedelta(minutes=15)
        store.save_connection(
            provider="oura",
            patient_id="p-gap-1",
            provider_user_id="oura-gap-1",
            access_token="tok-1",
            refresh_token="ref-1",
            expires_in=7200,
        )
        store.update_last_synced_at("oura", "p-gap-1", last_synced)
        store.update_last_data_at("oura", "p-gap-1", last_data)
        store.update_last_reconciled_at("oura", "p-gap-1", now - timedelta(hours=1))

        calls = []

        class FakeProvider:
            supports_periodic_sync = True
            max_backfill_days = 90
            backfill_chunk_days = 7

            async def request_backfill(self, **kwargs):
                calls.append((kwargs["start_time"], kwargs["end_time"]))
                # First call
                if len(calls) == 1:
                    return {
                        "status": "synced",
                        "records_published": 1,
                        "latest_data_at": now.isoformat(),
                    }
                return {"status": "synced", "records_published": 5, "latest_data_at": None}

        class FakePublisher:
            pass

        class FakeOutbox:
            pass

        monkeypatch.setattr("app.main.get_provider", lambda _name: FakeProvider())

        stats = await run_periodic_sync_once(
            store=store,
            publisher=FakePublisher(),
            outbox=FakeOutbox(),
            now=now,
        )
        assert stats["synced"] == 1
        assert len(calls) == 2
        # Gap fill start should be last_data - 15m, end should be fast poll effective_start (last_synced - 15m)
        assert calls[1][0] == last_data - timedelta(minutes=15)
        assert calls[1][1] == last_synced - timedelta(minutes=15)

        # Second: 0 records -> no gap-fill, no loop, but reconciliation triggers after 12h
        calls.clear()
        store.update_last_reconciled_at("oura", "p-gap-1", now - timedelta(hours=13))

        class EmptyFastPollProvider:
            supports_periodic_sync = True
            max_backfill_days = 90
            backfill_chunk_days = 7

            async def request_backfill(self, **kwargs):
                calls.append((kwargs["start_time"], kwargs["end_time"]))
                return {"status": "synced", "records_published": 0, "latest_data_at": None}

        monkeypatch.setattr("app.main.get_provider", lambda _name: EmptyFastPollProvider())
        later = now + timedelta(minutes=15)
        stats2 = await run_periodic_sync_once(
            store=store,
            publisher=FakePublisher(),
            outbox=FakeOutbox(),
            now=later,
        )
        assert stats2["synced"] == 1
        # Fast poll + 1 daily reconciliation call
        assert len(calls) == 2
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_periodic_sync_pending_catchup_and_hourly_gap_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_OVERLAP_MINUTES", "15")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_GAP_FILL_THRESHOLD_MINUTES", "30")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_GAP_PROBE_INTERVAL_MINUTES", "60")
    monkeypatch.setenv("CLOUD_CONNECTOR_PERIODIC_SYNC_RECONCILE_INTERVAL_HOURS", "12")
    get_settings.cache_clear()

    try:
        store = ConnectionStore(str(tmp_path / "conn.json"))
        now = datetime(2026, 12, 26, 16, 15, tzinfo=timezone.utc)
        catchup_from = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)
        store.save_connection(
            provider="oura",
            patient_id="p-catchup-1",
            provider_user_id="oura-catchup-1",
            access_token="tok-1",
            refresh_token="ref-1",
            expires_in=7200,
        )
        store.update_last_synced_at("oura", "p-catchup-1", now - timedelta(minutes=15))
        store.update_last_data_at("oura", "p-catchup-1", now - timedelta(minutes=15))
        store.update_last_reconciled_at("oura", "p-catchup-1", now - timedelta(hours=1))
        store.set_pending_catchup_from(
            "oura",
            "p-catchup-1",
            catchup_from,
            not_before=now + timedelta(minutes=10),
        )

        calls = []

        class CatchupProvider:
            supports_periodic_sync = True
            max_backfill_days = 90
            backfill_chunk_days = 7

            async def request_backfill(self, **kwargs):
                calls.append((kwargs["start_time"], kwargs["end_time"]))
                return {
                    "status": "synced",
                    "records_published": 40,
                    "latest_data_at": kwargs["end_time"].isoformat(),
                }

        monkeypatch.setattr("app.main.get_provider", lambda _name: CatchupProvider())
        # Before not_before cooldown elapses: catch-up stays pending and only tight window runs
        early = now + timedelta(minutes=2)
        stats_early = await run_periodic_sync_once(
            store=store, publisher=MagicMock(), outbox=MagicMock(), now=early
        )
        assert stats_early["synced"] == 1
        assert calls == [(now - timedelta(minutes=30), early)]
        assert store.get_connection("oura", "p-catchup-1")["pending_catchup_from"] == catchup_from.isoformat()

        # Once cooldown elapses: one-shot catch-up runs and clears pending_catchup_from
        calls.clear()
        ready = now + timedelta(minutes=15)
        stats = await run_periodic_sync_once(
            store=store, publisher=MagicMock(), outbox=MagicMock(), now=ready
        )
        assert stats["synced"] == 1
        assert calls == [(catchup_from, ready)]
        assert store.get_connection("oura", "p-catchup-1")["pending_catchup_from"] is None
        assert store.get_connection("oura", "p-catchup-1")["pending_catchup_not_before"] is None

        # Next cycle 15m later returns to tight 30m window
        calls.clear()
        later = ready + timedelta(minutes=15)
        await run_periodic_sync_once(
            store=store, publisher=MagicMock(), outbox=MagicMock(), now=later
        )
        assert calls == [(ready - timedelta(minutes=15), later)]

        # 3h later with 0 records in recent 30m window: hourly gap-only probe checks and schedules follow-up catch-up
        calls.clear()
        t_stale = later + timedelta(hours=3)
        store.update_last_synced_at("oura", "p-catchup-1", t_stale - timedelta(minutes=15))
        store.update_last_data_at("oura", "p-catchup-1", later)

        class EmptyFastThenGapProvider:
            supports_periodic_sync = True
            max_backfill_days = 90
            backfill_chunk_days = 7

            async def request_backfill(self, **kwargs):
                calls.append((kwargs["start_time"], kwargs["end_time"]))
                if len(calls) == 1:
                    return {"status": "synced", "records_published": 0, "latest_data_at": None}
                return {
                    "status": "synced",
                    "records_published": 12,
                    "latest_data_at": (later + timedelta(hours=1)).isoformat(),
                }

        monkeypatch.setattr("app.main.get_provider", lambda _name: EmptyFastThenGapProvider())
        await run_periodic_sync_once(
            store=store, publisher=MagicMock(), outbox=MagicMock(), now=t_stale
        )
        assert len(calls) == 2
        assert calls[0] == (t_stale - timedelta(minutes=30), t_stale)
        assert calls[1] == (later - timedelta(minutes=15), t_stale - timedelta(minutes=30))
        conn_after_probe = store.get_connection("oura", "p-catchup-1")
        assert conn_after_probe["pending_catchup_from"] == (later - timedelta(minutes=15)).isoformat()
        assert conn_after_probe["pending_catchup_not_before"] == (t_stale + timedelta(minutes=10)).isoformat()
    finally:
        get_settings.cache_clear()
