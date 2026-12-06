import base64
import csv
import hashlib
import io
import json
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


@pytest.mark.parametrize("failure", [None, "protected", "storage", "export", "duplicate", "wrong hash", "wrong value"])
def test_check_uses_separate_credentials_and_verifies_its_own_export(monkeypatch, failure):
    upload_id = str(uuid4())
    saved = {}

    def request(stage, url, token, *, expected, data=None, **options):
        if stage == "Export access without credentials":
            assert token is None and 200 not in expected
            if failure == "protected":
                raise check.CheckFailed("Unexpected public export")
            return b""
        if stage == "Upload":
            assert token == TOKEN and expected == (202,)
            reading = json.loads(data)["measurements"]["instantaneous"][0]
            saved.update(reading)
            saved["digest"] = hashlib.sha256(data).hexdigest()
        if stage in ("Upload", "Receipt lookup"):
            assert token == TOKEN
            if stage == "Receipt lookup":
                assert url.endswith("/" + upload_id)
            return json.dumps({"acceptanceId": upload_id, "status": "archived", "rawSha256": saved["digest"],
                               "recordCount": 1, "readingCount": 1, "sourceIdentifiedCount": 1, "normalizedCount": 1,
                               "storedConfirmedCount": 1, "processingState": "blocked" if failure == "storage"
                               else "storage-observed"}).encode()
        assert token == "synthetic-export"
        if url.endswith("/api/extraction/ready"):
            return b'{"status":"ok"}'
        assert "export.csv?" in url and PATIENT in url
        if failure == "export":
            raise check.CheckFailed("Authorized CSV export: HTTP 403")
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["timestamp", "patient_id", "measurement", "value", "fields"])
        for _ in range(2 if failure == "duplicate" else 1):
            writer.writerow([saved["timestamp"], PATIENT, "heart-rate", 99 if failure == "wrong value" else 72,
                             json.dumps({"source_record_id": saved["sourceRecordId"], "source_id": check.SOURCE,
                                         "ingestion_raw_sha256": "other" if failure == "wrong hash" else saved["digest"]})])
        return out.getvalue().encode()

    monkeypatch.setattr(check, "request", request)
    if failure:
        with pytest.raises(check.CheckFailed):
            check.run("http://localhost", PATIENT, TOKEN, "synthetic-export")
    else:
        check.run("http://localhost", PATIENT, TOKEN, "synthetic-export")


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
