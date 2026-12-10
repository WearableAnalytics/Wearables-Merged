"""scripts/openmhc_replay.py must produce uploads this service accepts. Synthetic values only."""

import importlib.util
import json
import math
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from authlib.jose import JsonWebToken

from app.contracts import parse_upload

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("openmhc_replay", ROOT / "scripts/openmhc_replay.py")
replay = importlib.util.module_from_spec(spec)
sys.modules["openmhc_replay"] = replay
spec.loader.exec_module(replay)

NAN = math.nan


def hours(start, n):
    return [start + timedelta(hours=i) for i in range(n)]


def row(**channels):
    values = [NAN] * 19
    for name, value in channels.items():
        values[getattr(replay, name.upper())] = value
    return values


@pytest.fixture
def participant():
    # 22:00 -> 03:00 overnight, then a two-hour gap, then two more hours.
    times = hours(datetime(2001, 1, 1, 22), 5) + hours(datetime(2001, 1, 2, 5), 2)
    values = [
        row(watch_steps=120, iphone_steps=90, watch_hr=61.5, sleep_inbed=1),
        row(iphone_steps=40, iphone_distance=30, sleep_inbed=1, sleep_asleep=1),
        row(watch_steps=0, sleep_inbed=1, sleep_asleep=1, watch_energy=1500),
        row(sleep_asleep=1, iphone_flights=2),
        row(sleep_asleep=0),
        row(watch_hr=95, iphone_steps=800),
        row(iphone_steps=700),
    ]
    values[5][replay.WORKOUTS[2]] = 1  # running
    values[6][replay.WORKOUTS[0]] = 1  # walking
    values[6][replay.WORKOUTS[2]] = 1  # running, same hour: still one exercise record
    return replay.Participant("synthetic-1", times, values)


def test_conversion_follows_the_channel_rules(participant):
    readings = replay.convert(participant, UTC)
    steps = [
        (r["periodStart"], r["value"], r["sourceDeviceId"]) for r in readings["cumulative"] if r["type"] == "STEPS"
    ]
    assert steps == [
        ("2001-01-01T22:00:00+00:00", 120.0, "apple-watch"),
        ("2001-01-01T23:00:00+00:00", 40.0, "iphone"),
        ("2001-01-02T05:00:00+00:00", 800.0, "iphone"),
        ("2001-01-02T06:00:00+00:00", 700.0, "iphone"),
    ]  # the observed zero at midnight is not sent
    assert readings["instantaneous"] == []  # hourly_trajectory heart rate is unusable
    energy = [r for r in readings["cumulative"] if r["type"] == "ACTIVE_ENERGY_BURNED"]
    assert energy[0]["unit"] == "CALORIE" and energy[0]["value"] == 1500.0 * 60  # hourly mean -> total

    from_minutes = replay.convert(participant, UTC, from_minutes=True)
    assert [r["value"] for r in from_minutes["instantaneous"]] == [61.5, 95.0]
    energy = [r for r in from_minutes["cumulative"] if r["type"] == "ACTIVE_ENERGY_BURNED"]
    assert energy[0]["value"] == 1500.0

    duration = {(r["type"], r["startTime"], r["endTime"], r["value"]) for r in readings["duration"]}
    assert duration == {
        ("SLEEP_IN_BED", "2001-01-01T22:00:00+00:00", "2001-01-02T01:00:00+00:00", 180.0),
        ("SLEEP_ASLEEP", "2001-01-01T23:00:00+00:00", "2001-01-02T02:00:00+00:00", 180.0),
        ("EXERCISE_TIME", "2001-01-02T05:00:00+00:00", "2001-01-02T07:00:00+00:00", 120.0),
    }
    exercise = next(r for r in readings["duration"] if r["type"] == "EXERCISE_TIME")
    assert exercise["workoutActivityTypes"] == "HKWorkoutActivityTypeRunning,HKWorkoutActivityTypeWalking"


def test_gaps_end_runs():
    times = [datetime(2001, 1, 1, 0), datetime(2001, 1, 1, 1), datetime(2001, 1, 1, 5)]
    assert list(replay._runs(times, [True, True, True])) == [(0, 1), (2, 2)]
    assert list(replay._runs(times, [True, None, True])) == [(0, 0), (2, 2)]


def test_every_batch_passes_the_v1_contract(participant, claims, settings):
    readings = replay.convert(participant, UTC, shift=timedelta(days=9000))
    bodies = replay.batches(readings, "test", max_readings=3)
    assert len(bodies) > 1
    seen, accepted = set(), 0
    for body in bodies:
        upload = parse_upload(body, claims, None, settings)
        accepted += upload["reading_count"]
        for record in upload["records"]:
            data = json.loads(record["payload"])
            assert data["participantId"] == claims["patientId"]
            for category, items in data["measurements"].items():
                for reading in items:
                    key = (reading["type"], replay._reading_start(category, reading))
                    assert key not in seen  # one record per series and start time
                    seen.add(key)
    assert accepted == sum(len(items) for items in readings.values())
    assert replay.batches(readings, "test", max_readings=3) == bodies  # deterministic bytes for reruns


def test_body_size_limit_splits_batches(participant):
    readings = replay.convert(participant, UTC)
    bodies = replay.batches(readings, "test", max_readings=1000, max_bytes=1500)
    assert len(bodies) > 1 and all(len(b) <= 1500 for b in bodies)


def test_types_are_known_to_the_mapper(participant):
    mapping = (ROOT / "services/backend/fhir-mapper-validator/config/mapping-2026-01-28.yaml").read_text()
    keys = set(re.findall(r"- key: ([a-z-]+)$", mapping, re.M))
    readings = replay.convert(participant, UTC)
    types = {r["type"] for items in readings.values() for r in items}
    assert {t.lower().replace("_", "-") for t in types} <= keys


def test_minted_token_matches_the_import_service_checks(settings, claims):
    token = replay.mint_case_token(
        claims["caseId"], claims["patientId"], settings.jwt_secret, settings.registration_issuer, timedelta(hours=1)
    )
    decoded = JsonWebToken(["HS256"]).decode(token, settings.jwt_secret, claims_options={"exp": {"essential": True}})
    decoded.validate()
    assert decoded["type"] == "case-verification"
    assert decoded["iss"] == settings.registration_issuer
    assert decoded["sub"] == decoded["caseId"] == claims["caseId"]
    assert decoded["patientId"] == claims["patientId"]


def test_refuses_to_write_inside_the_repository():
    with pytest.raises(SystemExit):
        replay._refuse_inside_repo(ROOT / "scripts/out")


def test_minute_runs_give_exact_intervals(participant, claims, settings):
    np = pytest.importorskip("numpy")
    start = datetime(2001, 1, 1, 23, 50)
    times = [start + timedelta(minutes=i) for i in range(20)] + [datetime(2001, 1, 2, 6, 0)]
    values = np.full((len(times), 19), np.nan)
    values[2:15, replay.SLEEP_ASLEEP] = 1  # 23:52 to 00:05, across midnight
    values[0:20, replay.SLEEP_INBED] = 1  # in bed until 00:10, then a gap
    values[20, replay.SLEEP_INBED] = 1  # an isolated minute after the gap is its own run
    values[5:8, replay.WORKOUTS[9]] = 1  # yoga
    runs = replay.minute_runs(times, values)
    assert [(a.isoformat(), b.isoformat()) for a, b, _ in runs["SLEEP_ASLEEP"]] == [
        ("2001-01-01T23:52:00", "2001-01-02T00:05:00")
    ]
    assert len(runs["SLEEP_IN_BED"]) == 2
    ((_, _, extra),) = runs["EXERCISE_TIME"]
    assert extra == {"aggregation": "minute-flag-run", "workoutActivityTypes": "HKWorkoutActivityTypeYoga"}

    readings = replay.convert(participant, UTC, runs=runs)
    asleep = next(r for r in readings["duration"] if r["type"] == "SLEEP_ASLEEP")
    assert asleep["value"] == asleep["durationMinutes"] == 13.0
    for body in replay.batches(readings, "test"):
        parse_upload(body, claims, None, settings)


def test_streams_minute_runs_from_a_daily_archive(tmp_path):
    np = pytest.importorskip("numpy")
    pa = pytest.importorskip("pyarrow")
    import tarfile

    from pyarrow import ipc

    def day(asleep_minutes):
        values = np.full((19, 1440), np.nan, dtype="float32")
        values[replay.SLEEP_ASLEEP, list(asleep_minutes)] = 1
        values[replay.WATCH_HR, 600:660] = 0  # 10:00-11:00: unmeasured minutes are 0 ...
        values[replay.WATCH_HR, [600, 601]] = [1.0, 1.5]  # ... two measured, in beats per second
        values[replay.WATCH_STEPS, 600:610] = 12
        values[replay.WATCH_ENERGY, 600:660] = 100  # cal per minute
        return values.tolist()

    rows = [  # synthetic participant-days; "other" must be ignored
        ("synthetic-1", "2001-01-01", day(range(1380, 1440))),  # 23:00 to midnight
        ("other", "2001-01-01", day(range(0, 60))),
        ("synthetic-1", "2001-01-02", day(range(0, 90))),  # continues until 01:30
    ]
    table = pa.table(
        {
            "user_id": [r[0] for r in rows],
            "date": [r[1] for r in rows],
            "values": pa.array([r[2] for r in rows], type=pa.list_(pa.list_(pa.float32()))),
            "channel_names": [replay.CHANNEL_NAMES] * len(rows),
        }
    )
    arrow = tmp_path / "data-00000-of-00001.arrow"
    with ipc.new_stream(arrow, table.schema) as writer:
        for batch in table.to_batches(max_chunksize=1):
            writer.write_batch(batch)
    archive = tmp_path / "daily_hf_xs.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(arrow, arcname="daily_hf/data-00000-of-00001.arrow")

    hourly, runs = replay.load_minute_data(archive, {"synthetic-1"})["synthetic-1"]
    assert [(a.isoformat(), b.isoformat()) for a, b, _ in runs["SLEEP_ASLEEP"]] == [
        ("2001-01-01T23:00:00", "2001-01-02T01:30:00")
    ]
    assert len(hourly.times) == 48 and hourly.times[10] == datetime(2001, 1, 1, 10)
    ten = hourly.values[10]
    assert ten[replay.WATCH_HR] == 75.0  # mean of measured minutes, 1.25/s -> bpm
    assert ten[replay.WATCH_STEPS] == 120.0 and ten[replay.WATCH_ENERGY] == 6000.0
    assert math.isnan(hourly.values[9][replay.WATCH_HR])
    assert replay.load_minute_data(tmp_path, {"synthetic-1"}).keys() == {"synthetic-1"}


def test_minted_token_passes_the_service_verifier(monkeypatch):
    import uuid
    from datetime import timedelta

    from fastapi.security import HTTPAuthorizationCredentials

    from app import config, security

    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    monkeypatch.setenv("JWT_ISSUER", "wearables-bff")
    config.get_settings.cache_clear()
    case_id, patient_id = str(uuid.uuid4()), str(uuid.uuid4())
    token = replay.mint_case_token(case_id, patient_id, "x" * 40, "wearables-bff", timedelta(hours=6))
    try:
        claims = security.verify_case_verification_token(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        )
    finally:
        config.get_settings.cache_clear()
    assert claims["caseId"] == case_id and claims["patientId"] == patient_id


def test_case_setup_sends_the_db_lord_operator_token(monkeypatch):
    calls = []

    def fake_http(method, url, body=None, token=None, attempts=4, extra_headers=None):
        calls.append((method, url.split("?")[0], extra_headers))
        if method == "GET" and "/cases" in url:
            return 200, []
        if method == "GET":
            return 200, {"items": []}
        return 201, {"id": f"id-{len(calls)}"}

    monkeypatch.setattr(replay, "http", fake_http)
    patient_id, case_id = replay.ensure_case("http://db-lord", "synthetic-1", "v1", "operator-secret")
    assert (patient_id, case_id) == ("id-2", "id-4")
    assert [c[:2] for c in calls] == [
        ("GET", "http://db-lord/patients/"),
        ("POST", "http://db-lord/patients/"),
        ("GET", "http://db-lord/patients/id-2/cases"),
        ("POST", "http://db-lord/cases/"),
    ]
    assert all(c[2] == {"X-Legacy-Operator-Token": "operator-secret"} for c in calls)


def test_reads_portal_case_tokens(tmp_path):
    import base64
    import json
    import time

    def token(claims):
        part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return f"header.{part}.signature"

    good = {"type": "case-verification", "caseId": "c-1", "patientId": "p-1", "exp": time.time() + 3600}
    path = tmp_path / "tokens.txt"
    path.write_text(f"# portal tokens\n\n{token(good)}\n")
    assert replay.read_case_tokens(path) == [(token(good), "c-1", "p-1")]
    path.write_text(token({**good, "exp": time.time() + 60}))
    with pytest.raises(SystemExit, match="expires"):
        replay.read_case_tokens(path)
    path.write_text("not-a-token")
    with pytest.raises(SystemExit, match="one portal case token"):
        replay.read_case_tokens(path)


def test_verify_tolerates_a_service_without_archive(monkeypatch, capsys):
    def no_archive(*_args, **_kwargs):
        raise RuntimeError('GET x -> 404: {"detail":"Upload archive is unconfigured"}')

    monkeypatch.setattr(replay, "http", no_archive)
    replay.verify("https://example.invalid/import", "token", ["receipt"], 5)
    assert "not trackable" in capsys.readouterr().out


def test_minute_loader_keeps_only_the_newest_days(tmp_path):
    np = pytest.importorskip("numpy")
    pa = pytest.importorskip("pyarrow")
    from pyarrow import ipc

    days = [f"2001-01-{d:02d}" for d in (5, 1, 3, 2, 4)]  # out of order on purpose
    blank = np.full((19, 1440), np.nan, dtype="float32").tolist()
    table = pa.table(
        {
            "user_id": ["synthetic-1"] * len(days),
            "date": days,
            "values": pa.array([blank] * len(days), type=pa.list_(pa.list_(pa.float32()))),
        }
    )
    with ipc.new_stream(tmp_path / "data-00000-of-00001.arrow", table.schema) as writer:
        writer.write_table(table)

    hourly, _ = replay.load_minute_data(tmp_path, {"synthetic-1"}, keep_days=1)["synthetic-1"]
    assert sorted({t.date().isoformat() for t in hourly.times}) == ["2001-01-03", "2001-01-04", "2001-01-05"]
    everything, _ = replay.load_minute_data(tmp_path, {"synthetic-1"})["synthetic-1"]
    assert len(everything.times) == 5 * 24
