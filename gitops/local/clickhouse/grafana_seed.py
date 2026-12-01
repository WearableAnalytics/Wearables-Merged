"""Upload synthetic readings through importservice and wait for their receipts."""

import asyncio
import os
import time
from datetime import datetime

import httpx
import psycopg
from authlib.jose import JsonWebToken

START = "2026-10-30T10:15:00Z"
END = "2026-10-30T10:45:00Z"


def token(case, patient):
    return (
        JsonWebToken(["HS256"])
        .encode(
            {"alg": "HS256"},
            {
                "iss": "wearables-bff",
                "type": "case-verification",
                "exp": int(time.time()) + 600,
                "sub": str(case),
                "caseId": str(case),
                "patientId": str(patient),
            },
            os.environ["JWT_SECRET"],
        )
        .decode()
    )


async def upload(api, case, patient, start=START, end=END, *, measurements=None):
    duration = (
        datetime.fromisoformat(end) - datetime.fromisoformat(start)
    ).total_seconds() / 60
    payload = {
        "deviceInfo": {"platform": "iOS", "deviceId": "fixture-installation"},
        "batchInfo": {
            "collectionStart": start,
            "collectionEnd": end,
            "lastSendTime": None,
        },
        "measurements": measurements or {
            "duration": [
                {
                    "type": "WORKOUT_ELAPSED_TIME",
                    "value": duration,
                    "unit": "MINUTE",
                    "startTime": start,
                    "endTime": end,
                    "durationMinutes": duration,
                }
            ]
        },
        "sourceName": "Synthetic workout",
        "timestamp": end,
    }
    headers = {"Authorization": f"Bearer {token(case, patient)}"}
    reply = await api.post("/ingest", headers=headers, json=payload)
    reply.raise_for_status()
    receipt = reply.json()
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        reply = await api.get(f"/ingest/{receipt['acceptanceId']}", headers=headers)
        reply.raise_for_status()
        current = reply.json()
        if current["storedConfirmedCount"] == 1:
            return
        if current["rejectedCount"]:
            raise AssertionError(f"Upload rejected: {current}")
        await asyncio.sleep(1)
    raise AssertionError("Upload was not confirmed")


async def main():
    patient, case, actor = (os.environ[f"FIXTURE_{name}"] for name in ("PATIENT", "CASE", "ACTOR"))
    with psycopg.connect(
        host=os.environ["POSTGRES_SERVER"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    ) as db:
        db.execute(
            "INSERT INTO patients (id, charite_id, name) VALUES (%s, %s, 'Synthetic fixture')",
            (patient, patient),
        )
        db.execute(
            "INSERT INTO cases (id, patient_id, status) VALUES (%s, %s, 'PLANNED')",
            (case, patient),
        )
        db.execute(
            """INSERT INTO control_users
               (id, email, is_admin, roles, status, auth_version, revision, request_state, created_at, updated_at)
               VALUES (%s, %s, false, '["practitioner"]', 'approved', 1, 1, '{}', now(), now())""",
            (actor, f"{actor}@example.test"),
        )

    async with httpx.AsyncClient(
        base_url="http://importservice:8000", timeout=15
    ) as api:
        await upload(api, case, patient)
        for timestamp, value in [(START, 70), ("2026-10-30T10:15:30Z", 80), (END, 90)]:
            await upload(
                api,
                case,
                patient,
                measurements={"instantaneous": [
                    {"type": "HEART_RATE", "value": value, "unit": "BEATS_PER_MINUTE", "timestamp": timestamp}
                ]},
            )
    print("Dashboard seed loaded")


if __name__ == "__main__":
    asyncio.run(main())
