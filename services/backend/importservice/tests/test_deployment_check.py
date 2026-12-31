import base64
import csv
import hashlib
import io
import json
import sys
from uuid import uuid4

import pytest

from app import deployment_check as check

PATIENT = str(uuid4())
CLAIMS = json.dumps({"patientId": PATIENT, "type": "case-verification"}).encode()
TOKEN = "header." + base64.urlsafe_b64encode(CLAIMS).decode().rstrip("=") + ".test"


def test_rejects_mismatched_patient_and_non_tls_remote_before_any_request():
    for url, patient in [("http://example.org", PATIENT), ("https://example.org", str(uuid4()))]:
        with pytest.raises(check.CheckFailed, match="Setup"):
            check.run(url, patient, TOKEN, "synthetic")


def test_rejects_an_acknowledgement_without_a_matching_durable_receipt():
    obj = {"acceptanceId": str(uuid4()), "status": "archived", "rawSha256": "abc", "recordCount": 1,
           "readingCount": 1, "sourceIdentifiedCount": 1}
    with pytest.raises(check.CheckFailed, match="archive proof"):
        check.receipt(json.dumps(obj), "different")
    with pytest.raises(check.CheckFailed, match="archive proof"):
        check.receipt(json.dumps(obj), "abc", str(uuid4()))
    del obj["sourceIdentifiedCount"]
    with pytest.raises(check.CheckFailed, match="archive proof"):
        check.receipt(json.dumps(obj), "abc")


@pytest.mark.parametrize("scenario", [None, "retry", "protected", "storage", "export", "duplicate", "wrong hash", "wrong value",
                                      "export with import fields"])
def test_check_uses_separate_credentials_and_verifies_its_own_export(monkeypatch, scenario):
    upload_id = str(uuid4())
    saved = {}
    uploads = []
    lookups = []

    def request(stage, url, token, *, expected, data=None, **options):
        if stage == "Export access without credentials":
            assert token is None and 200 not in expected
            if scenario == "protected":
                raise check.CheckFailed("Unexpected public export")
            return b""
        if stage == "Upload":
            assert token == TOKEN and expected == (202,)
            uploads.append(url)
            reading = json.loads(data)["measurements"]["instantaneous"][0]
            saved.update(reading)
            saved["digest"] = hashlib.sha256(data).hexdigest()
        if stage in ("Upload", "Receipt lookup"):
            assert token == TOKEN
            if stage == "Receipt lookup":
                lookups.append(url)
                assert url.endswith("/" + upload_id)
                if scenario == "retry" and len(lookups) <= 3:
                    raise check.UnexpectedStatus(stage, (502, 503, 504)[len(lookups) - 1])
            return json.dumps({"acceptanceId": upload_id, "status": "archived", "rawSha256": saved["digest"],
                               "recordCount": 1, "readingCount": 1, "sourceIdentifiedCount": 1, "normalizedCount": 1,
                               "storedConfirmedCount": 1, "processingState": "blocked" if scenario == "storage"
                               else "storage-observed"}).encode()
        assert token == "synthetic-export"
        if url.endswith("/api/extraction/ready"):
            return b'{"status":"ok"}'
        assert PATIENT in url
        fields = {"source_record_id": saved["sourceRecordId"], "source_id": check.SOURCE}
        stored = {"ingestion_raw_sha256": "other" if scenario == "wrong hash" else saved["digest"]}
        if stage == "Stored hash":
            assert "/v1/measurements?" in url
            return json.dumps({"items": [{"fields": fields | stored}]}).encode()
        assert "export.csv?" in url
        if scenario == "export":
            raise check.CheckFailed("Authorized CSV export: HTTP 403")
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["timestamp", "patient_id", "measurement", "value", "fields"])
        for _ in range(2 if scenario == "duplicate" else 1):
            writer.writerow([saved["timestamp"], PATIENT, "heart-rate", 99 if scenario == "wrong value" else 72,
                             json.dumps(fields | stored if scenario == "export with import fields" else fields)])
        return out.getvalue().encode()

    monkeypatch.setattr(check, "request", request)
    if scenario not in (None, "retry", "export with import fields"):
        with pytest.raises(check.CheckFailed):
            check.run("http://localhost", PATIENT, TOKEN, "synthetic-export")
    else:
        monkeypatch.setattr(check.time, "sleep", lambda _: None)
        check.run("http://localhost", PATIENT, TOKEN, "synthetic-export")
        assert uploads == ["http://localhost/import/ingest"]
        assert lookups == [uploads[0] + "/" + upload_id] * (4 if scenario == "retry" else 1)


def test_storage_deadline_expires_without_accepting_an_unconfirmed_reading(monkeypatch):
    saved = {}
    upload_id = str(uuid4())

    def request(stage, url, token, *, expected, data=None, **options):
        if stage == "Export access without credentials":
            return b""
        if data:
            saved["rawSha256"] = hashlib.sha256(data).hexdigest()
        return json.dumps(saved | {
            "acceptanceId": upload_id, "status": "archived", "recordCount": 1, "sourceIdentifiedCount": 1,
            "readingCount": 1, "processingState": "awaiting-processing", "storedConfirmedCount": 0,
        }).encode()

    clock = [0.0]
    monkeypatch.setattr(check, "request", request)
    monkeypatch.setattr(check.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(check.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    with pytest.raises(check.CheckFailed, match="deadline exceeded.*awaiting-processing"):
        check.run("http://localhost", PATIENT, TOKEN, "synthetic-export", wait_seconds=3)


@pytest.mark.parametrize("status,expected_delays", [(401, []), (403, []), (404, []), (500, []), (503, [1, 2, 4])])
def test_receipt_retries_only_transient_statuses_with_a_fixed_budget(monkeypatch, status, expected_delays):
    calls = []
    delays = []

    def unavailable(stage, url, token, **options):
        calls.append(url)
        raise check.UnexpectedStatus(stage, status)

    monkeypatch.setattr(check, "request", unavailable)
    monkeypatch.setattr(check.time, "sleep", delays.append)
    with pytest.raises(check.UnexpectedStatus, match=f"Receipt lookup: HTTP {status}"):
        check.wait_for_storage("https://test/receipt", "token", "digest", "id", 100)
    assert delays == expected_delays
    assert len(calls) == len(expected_delays) + 1


def test_receipt_backoff_shares_original_deadline(monkeypatch):
    clock = [0]
    timeouts = []

    def unavailable(stage, url, token, **options):
        timeouts.append(options["timeout"])
        raise check.UnexpectedStatus(stage, 504)

    monkeypatch.setattr(check, "request", unavailable)
    monkeypatch.setattr(check.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(check.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    with pytest.raises(check.CheckFailed, match="deadline exceeded.*last HTTP 504"):
        check.wait_for_storage("https://test/receipt", "token", "digest", "id", 2)
    assert timeouts == [2, 1]
    assert clock[0] == 2


def test_cli_times_failed_step_and_total_without_printing_credentials(monkeypatch, capsys):
    monkeypatch.setenv("SMOKE_PATIENT_ID", PATIENT)
    monkeypatch.setenv("SMOKE_CASE_TOKEN", TOKEN)
    monkeypatch.setenv("SMOKE_BASE_URL", "http://localhost")
    monkeypatch.setenv("SMOKE_EXPORT_TOKEN", "private-export-test")
    monkeypatch.setattr(sys, "argv", ["deployment_check"])
    clock = [1.0]

    def request(stage, url, token, **options):
        clock[0] += 0.125
        if stage == "Upload":
            raise check.UnexpectedStatus(stage, 503)
        return b""

    monkeypatch.setattr(check, "request", request)
    monkeypatch.setattr(check.time, "monotonic", lambda: clock[0])
    assert check.main() == 1
    out, err = capsys.readouterr()
    assert "TIME  Anonymous export check: 0.125 s" in out
    assert "TIME  Upload to archive acknowledgement: 0.125 s" in out
    assert "TIME  Total run: 0.250 s" in out
    assert "Receipt lookup" not in out
    assert err.strip() == "FAIL  Upload: HTTP 503"
    assert TOKEN not in out + err and "private-export-test" not in out + err
