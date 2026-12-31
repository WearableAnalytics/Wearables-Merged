"""Verify one synthetic reading through the public ingestion and export APIs."""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

SOURCE = "wearables-deployment-check"
VALUE = 72
MAX_RESPONSE = 256 * 1024
PENDING = {"awaiting-delivery", "awaiting-processing", "awaiting-storage"}


class CheckFailed(Exception):
    pass


class UnexpectedStatus(CheckFailed):
    def __init__(self, stage, status):
        super().__init__(f"{stage}: HTTP {status}")
        self.status = status


@contextmanager
def timed_step(name):
    start = time.monotonic()
    try:
        yield
    finally:
        print(f"TIME  {name}: {time.monotonic() - start:.3f} s", flush=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # The credentials belong only to the configured origin.


def request(stage, url, token, *, expected, data=None, headers=None, timeout=8):
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(url, data=data, headers=headers)
    try:
        try:
            response = build_opener(NoRedirect()).open(req, timeout=timeout)
        except HTTPError as exc:
            response = exc
        with response:
            if response.status not in expected:
                raise UnexpectedStatus(stage, response.status)
            if response.status in (401, 403):
                return b""
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise CheckFailed(f"{stage}: response too large")
            declared_length = response.headers.get("Content-Length")
            if declared_length is not None and declared_length != str(len(body)):
                raise CheckFailed(f"{stage}: incomplete response")
            return body
    except HTTPException as exc:
        raise CheckFailed(f"{stage}: incomplete HTTP response") from exc
    except (OSError, URLError) as exc:
        raise CheckFailed(f"{stage}: endpoint unavailable or TLS connection failed") from exc


def receipt(body, digest, expected_id=None):
    try:
        obj = json.loads(body)
        upload_id = str(UUID(obj["acceptanceId"]))
        valid = (obj["rawSha256"] == digest and obj["status"] == "archived"
                 and obj["readingCount"] == obj["recordCount"] == obj["sourceIdentifiedCount"] == 1
                 and (expected_id is None or upload_id == expected_id))
        if not valid:
            raise ValueError
        return obj
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CheckFailed("Receipt: missing or mismatched archive proof for this upload") from exc


def check_config(base, patient, case_token, export_token):
    try:
        url = urlsplit(base)
        if url.port == 0:
            raise ValueError("unusable port")
    except ValueError as exc:
        raise CheckFailed("Setup: invalid ingress address") from exc
    if (not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
            or url.path not in ("", "/") or not (url.scheme == "https" or (
                url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")))):
        raise CheckFailed("Setup: use an HTTPS ingress origin or a loopback HTTP origin")
    if not export_token or not case_token:
        raise CheckFailed("Setup: supply both the synthetic case token and the export token")
    try:
        # Accidental real-case writes must fail before POST. The importer verifies the JWT signature.
        _, payload, _ = case_token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if claims["type"] != "case-verification" or UUID(claims["patientId"]) != UUID(patient):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CheckFailed("Setup: case token does not match the configured synthetic patient") from exc


def verify_export(body, patient, record_id, instant):
    try:
        rows = csv.DictReader(io.StringIO(body.decode(), newline=""), strict=True)
        if not {"patient_id", "timestamp", "measurement", "fields", "value"}.issubset(rows.fieldnames or []):
            raise ValueError
        matches = 0
        for row in rows:
            if row["patient_id"] != patient or row["measurement"] != "heart-rate":
                raise ValueError
            fields = json.loads(row["fields"])
            if fields.get("source_record_id") != record_id:
                continue
            if (fields.get("source_id") != SOURCE
                    or datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) != instant
                    or float(row["value"]) != VALUE):
                raise ValueError
            matches += 1
        if matches != 1:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error) as exc:
        raise CheckFailed("Export: expected exactly one matching reading with its original value and source") from exc


def verify_stored_hash(body, record_id, digest):
    try:
        hashes = [item["fields"].get("ingestion_raw_sha256") for item in json.loads(body)["items"]
                  if item["fields"].get("source_record_id") == record_id]
        if hashes != [digest]:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CheckFailed("Stored hash: expected exactly one matching reading with the hash of the upload") from exc


def wait_for_storage(url, token, digest, upload_id, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    last_state = None
    last_http = None
    retries = 0
    retry_delays = (1, 2, 4)
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            body = request("Receipt lookup", url, token, expected=(200,), timeout=min(remaining, 8))
        except UnexpectedStatus as exc:
            last_http = exc.status
            if last_http not in (502, 503, 504) or retries == len(retry_delays):
                raise
            delay = min(retry_delays[retries], max(0, deadline - time.monotonic()))
            if delay <= 0:
                break
            retries += 1
            print(f"WAIT  Receipt lookup HTTP {last_http}; retry {retries}/{len(retry_delays)} in {delay:g} s", flush=True)
        else:
            last_http = None
            result = receipt(body, digest, upload_id)
            state = result.get("processingState")
            if state == "storage-observed" and result.get("storedConfirmedCount") == result.get("normalizedCount") == 1:
                if time.monotonic() < deadline:
                    return
                break
            if not isinstance(state, str) or state not in PENDING:
                reason = state if state in ("rejected", "partially-rejected", "blocked", "needs-review") else "invalid receipt state"
                raise CheckFailed(f"Storage: {reason}")
            if state != last_state:
                print(f"WAIT  {state}", flush=True)
                last_state = state
            delay = 2
        time.sleep(min(delay, max(0, deadline - time.monotonic())))
    detail = f", last HTTP {last_http}" if last_http else ""
    raise CheckFailed(f"Storage: deadline exceeded (last state: {last_state or 'unknown'}{detail})")


def run(base, patient, case_token, export_token, wait_seconds=120):
    check_config(base, patient, case_token, export_token)
    base = base.rstrip("/")
    patient = str(UUID(patient))
    instant = datetime.now(UTC)
    timestamp = instant.isoformat()
    record_id = str(uuid4())
    upload_url = base + "/import/ingest"
    readings_url = base + "/api/extraction/v1/measurements"
    query = "?" + urlencode({
        "measurement": "heart-rate", "patient_id": patient,
        "start": (instant - timedelta(seconds=1)).isoformat(),
        "end": (instant + timedelta(seconds=1)).isoformat(),
    })
    csv_url = readings_url + "/export.csv" + query
    with timed_step("Anonymous export check"):
        request("Export access without credentials", csv_url, None, expected=(401, 403))
    print("PASS  Export requires authentication", flush=True)

    body = json.dumps({
        "contractVersion": "wearables-numeric/1", "sourceId": SOURCE, "sourcePlatform": "synthetic",
        "sourceName": "Deployment check", "deviceInfo": {"platform": "synthetic", "deviceId": SOURCE},
        "timestamp": timestamp, "batchInfo": {"collectionStart": timestamp, "collectionEnd": timestamp},
        "measurements": {"instantaneous": [{"timestamp": timestamp, "type": "HEART_RATE",
            "sourceRecordId": record_id, "value": VALUE, "unit": "BEATS_PER_MINUTE"}]},
    }, separators=(",", ":")).encode()
    digest = hashlib.sha256(body).hexdigest()
    with timed_step("Upload to archive acknowledgement"):
        result = receipt(request("Upload", upload_url, case_token, expected=(202,), data=body,
                                 headers={"Content-Type": "application/json", "Idempotency-Key": record_id}), digest)
    upload_id = result["acceptanceId"]
    print(f"PASS  Upload archived (HTTP 202, matching SHA-256, receipt {upload_id})", flush=True)

    with timed_step("Archive acknowledgement to storage observation"):
        wait_for_storage(upload_url + "/" + upload_id, case_token, digest, upload_id, wait_seconds)
    print("PASS  Storage observed for this receipt", flush=True)
    with timed_step("Export readiness"):
        readiness = request("Export readiness (BFF -> extraction -> db-lord)", base + "/api/extraction/ready",
                            export_token, expected=(200,))
        try:
            if json.loads(readiness) != {"status": "ok"}:
                raise ValueError
        except ValueError as exc:
            raise CheckFailed("Export readiness: unexpected response") from exc
    with timed_step("Fetch and verify CSV"):
        verify_export(request("Authorized CSV export", csv_url, export_token, expected=(200,)),
                      patient, record_id, instant)
    print("PASS  Protected CSV returned this synthetic heart rate (72 bpm) with matching source and time", flush=True)
    # The export leaves out the fields of the import.
    with timed_step("Fetch and verify stored hash"):
        verify_stored_hash(request("Stored hash", readings_url + query, export_token, expected=(200,)), record_id, digest)
    print("PASS  Stored reading has the SHA-256 of the upload", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=120, help="seconds to wait for storage confirmation")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 600:
        parser.error("--timeout must be between 1 and 600 seconds")
    try:
        with timed_step("Total run"):
            run(
                base=os.environ.get("SMOKE_BASE_URL", ""),
                patient=os.environ.get("SMOKE_PATIENT_ID", ""),
                case_token=os.environ.get("SMOKE_CASE_TOKEN", ""),
                export_token=os.environ.get("SMOKE_EXPORT_TOKEN", ""),
                wait_seconds=args.timeout,
            )
    except CheckFailed as exc:
        print(f"FAIL  {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
