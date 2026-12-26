import copy
import json

import pytest
from cryptography.exceptions import InvalidTag

from app.contracts import INPUT_KIND, RESULT_KIND, parse_upload
from app.crypto import ArchiveCipher, digest, sign, verify


def test_archive_is_authenticated_and_bound_to_its_row(settings):
    cipher = ArchiveCipher(settings)
    key_id, blob = cipher.seal(b"original health data", "upload:one")
    assert b"original health data" not in blob
    assert cipher.open(key_id, blob, "upload:one") == b"original health data"
    with pytest.raises(InvalidTag):
        cipher.open(key_id, blob, "upload:two")
    with pytest.raises(InvalidTag):
        cipher.open(key_id, blob[:-1] + bytes([blob[-1] ^ 1]), "upload:one")


def test_pipeline_signature_cannot_be_changed_or_used_as_a_result(settings):
    key = settings.decode_key(settings.signing_key_b64)
    wire = sign({"value": 72}, key, INPUT_KIND)
    assert verify(wire, key, INPUT_KIND) == {"value": 72}
    envelope = json.loads(wire)
    envelope["payload"] = envelope["payload"][:-2] + "AA"
    with pytest.raises(ValueError):
        verify(json.dumps(envelope).encode(), key, INPUT_KIND)
    with pytest.raises(ValueError):
        verify(wire, key, RESULT_KIND)


def test_preserves_original_hash_binds_person_and_retains_sender(batch, claims, settings):
    batch["participantId"] = "forged-person"
    raw = json.dumps(batch, indent=3).encode()
    upload = parse_upload(raw, claims, None, settings)
    data = json.loads(upload["records"][0]["payload"])
    assert upload["raw"] == raw and upload["raw_sha256"] == digest(raw)
    assert data["participantId"] == claims["patientId"]
    assert data["caseId"] == claims["caseId"]
    assert data["deviceInfo"]["deviceId"] == "phone-installation-9"
    assert data["sourceId"] == batch["sourceId"]
    assert "authorizationToken" not in data["deviceInfo"]
    assert data["measurements"]["instantaneous"][0]["value"] == 72.12345678901234


def test_preserves_fractional_intervals_and_native_measuring_device(batch, claims, settings):
    batch["measurements"]["duration"] = [{
        "sourceRecordId": "sleep-1", "sourceDeviceId": "watch-1", "type": "SLEEP_LIGHT",
        "value": 1.5041666666666667, "unit": "MINUTE",
        "startTime": "2026-10-30T10:15:00Z", "endTime": "2026-10-30T10:16:30.250000Z",
        "durationMinutes": 1.5041666666666667,
    }]
    upload = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    data = json.loads(upload["records"][1]["payload"])
    reading = data["measurements"]["duration"][0]
    assert reading["sourceDeviceId"] == "watch-1"
    assert reading["durationMinutes"] == 1.5041666666666667
    assert data["sourceId"] == batch["sourceId"]


def test_whole_duration_keeps_the_historical_record_fingerprint(batch, claims, settings):
    from app.crypto import canonical
    reading = {
        "sourceRecordId": "duration-old", "type": "SLEEP_DEEP", "value": 1.0, "unit": "MINUTE",
        "startTime": "2026-10-30T10:15:00Z", "endTime": "2026-10-30T10:16:00Z", "durationMinutes": 1,
    }
    batch["measurements"]["duration"] = [reading]
    upload = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert upload["records"][1]["input_sha256"] == digest(canonical(["duration", reading]))


def test_source_identity_survives_a_new_upload_time_and_sender(batch, claims, settings):
    first = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    batch["timestamp"] = "2026-10-30T12:00:00Z"
    batch["deviceInfo"]["deviceId"] = "replacement-phone"
    second = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert first["raw_sha256"] != second["raw_sha256"]
    assert first["records"][0]["record_key"] == second["records"][0]["record_key"]
    assert first["records"][0]["input_sha256"] == second["records"][0]["input_sha256"]


def test_offsets_identify_the_same_source_instant(batch, claims, settings):
    first = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    batch["measurements"]["instantaneous"][0]["timestamp"] = "2026-10-30T12:15:00+02:00"
    second = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert first["records"][0]["input_sha256"] == second["records"][0]["input_sha256"]


def test_legacy_has_only_upload_identity_and_does_not_invent_source_ids(batch, claims, settings):
    batch.pop("contractVersion")
    batch.pop("sourceId")
    batch["measurements"]["instantaneous"][0].pop("sourceRecordId")
    first = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert first["records"][0]["identity_mode"] == "upload-only"
    batch["timestamp"] = "2026-10-30T12:00:00Z"
    second = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert first["records"][0]["record_key"] != second["records"][0]["record_key"]


@pytest.mark.parametrize("timestamp", ["2026-10-30T10:15:00", "2026-10-30T10:15:00.123456789Z", 123])
def test_v1_refuses_ambiguous_or_unrepresentable_times(batch, claims, settings, timestamp):
    batch["measurements"]["instantaneous"][0]["timestamp"] = timestamp
    with pytest.raises(ValueError):
        parse_upload(json.dumps(batch).encode(), claims, None, settings)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, 2**53 + 1])
def test_v1_refuses_non_finite_or_unrepresentable_values(batch, claims, settings, value):
    batch["measurements"]["instantaneous"][0]["value"] = value
    with pytest.raises(ValueError):
        parse_upload(json.dumps(batch).encode(), claims, None, settings)


def test_rejects_duplicate_json_keys(batch, claims, settings):
    raw = json.dumps(batch).encode().replace(b'"value": 72.12345678901234', b'"value": 72,"value": 74')
    with pytest.raises(ValueError):
        parse_upload(raw, claims, None, settings)


def test_record_payload_does_not_amplify_global_extras(batch, claims, settings):
    batch["unusedProviderMetadata"] = "x" * 100_000
    batch["deviceInfo"]["unusedExtra"] = "x" * 100_000
    upload = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert len(upload["records"][0]["payload"]) < 3000


def test_limits_empty_and_large_batches(batch, claims, settings):
    settings.max_readings = 1
    point = batch["measurements"]["instantaneous"][0]
    batch["measurements"]["instantaneous"].append(copy.deepcopy(point))
    with pytest.raises(ValueError):
        parse_upload(json.dumps(batch).encode(), claims, None, settings)

    batch["measurements"]["instantaneous"] = []
    with pytest.raises(ValueError):
        parse_upload(json.dumps(batch).encode(), claims, None, settings)


def test_existing_numeric_category_shapes_keep_their_distinct_time_fields(batch, claims, settings):
    batch["measurements"]["cumulative"] = [
        {
            "sourceRecordId": "steps-1",
            "type": "STEPS",
            "value": 100,
            "unit": "COUNT",
            "periodStart": "2026-10-30T10:00:00Z",
            "periodEnd": "2026-10-30T10:30:00Z",
            "duration": 1800,
        }
    ]
    batch["measurements"]["duration"] = [
        {
            "sourceRecordId": "sleep-1",
            "type": "SLEEP_ASLEEP",
            "value": 30,
            "unit": "MINUTE",
            "startTime": "2026-10-30T10:00:00Z",
            "endTime": "2026-10-30T10:30:00Z",
            "durationMinutes": 30,
        }
    ]
    upload = parse_upload(json.dumps(batch).encode(), claims, None, settings)
    assert upload["reading_count"] == 3 and len({r["record_key"] for r in upload["records"]}) == 3
    points = [json.loads(r["payload"])["measurements"] for r in upload["records"]]
    assert points[0]["instantaneous"][0]["timestamp"] == "2026-10-30T10:15:00Z"
    assert points[1]["cumulative"][0]["periodEnd"] == "2026-10-30T10:30:00Z"
    assert points[2]["duration"][0]["durationMinutes"] == 30


def _single(batch, claims, settings, **reading):
    batch["measurements"]["instantaneous"][0].update(reading)
    record = parse_upload(json.dumps(batch).encode(), claims, None, settings)["records"][0]
    return record, json.loads(record["payload"])["measurements"]["instantaneous"][0]


def test_local_offset_is_kept_but_does_not_change_the_record_fingerprint(batch, claims, settings):
    before, plain = _single(copy.deepcopy(batch), claims, settings, timestamp="2026-07-03T08:00:00Z")
    after, kept = _single(
        copy.deepcopy(batch), claims, settings, timestamp="2026-07-03T08:00:00Z", localUtcOffset="+02:00"
    )
    assert "localUtcOffset" not in plain
    assert kept["localUtcOffset"] == "+02:00"
    assert kept["timestamp"] == "2026-07-03T08:00:00Z"
    # A repeated record must not be refused as "An immutable source record changed".
    assert after["input_sha256"] == before["input_sha256"]
    assert after["record_key"] == before["record_key"]


def test_offset_in_the_timestamp_is_kept_and_plain_utc_stays_unknown(batch, claims, settings):
    _, spelled = _single(copy.deepcopy(batch), claims, settings, timestamp="2026-07-03T05:30:00-02:30")
    assert spelled["localUtcOffset"] == "-02:30"
    assert spelled["timestamp"] == "2026-07-03T08:00:00Z"
    _, utc = _single(copy.deepcopy(batch), claims, settings, timestamp="2026-07-03T08:00:00+00:00")
    assert "localUtcOffset" not in utc


@pytest.mark.parametrize("offset", ["Europe/Berlin", "+2", "+25:00", "+02:00,x=1"])
def test_invalid_local_offset_is_rejected(batch, claims, settings, offset):
    with pytest.raises(ValueError):
        _single(batch, claims, settings, localUtcOffset=offset)
