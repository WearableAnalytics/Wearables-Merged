"""Upload synthetic readings through importservice and wait for their receipts."""

import asyncio
import os
import time
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
from authlib.jose import JsonWebToken

DAYS = 7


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


def day_measurements(begin, day):
    """Return one day of readings: 16 active hours, then 8 hours of sleep."""

    def at(hours):
        return (begin + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")

    def instant(kind, hours, value, unit):
        return {"type": kind, "value": value, "unit": unit, "timestamp": at(hours)}

    def total(kind, hours, value, unit):
        return {
            "type": kind,
            "value": value,
            "unit": unit,
            "periodStart": at(hours),
            "periodEnd": at(hours + 2),
            "duration": 120,
        }

    def duration(kind, hours, minutes):
        return {
            "type": kind,
            "value": minutes,
            "unit": "MINUTE",
            "startTime": at(hours),
            "endTime": at(hours + minutes / 60),
            "durationMinutes": minutes,
        }

    instantaneous, cumulative = [], []
    for step in range(48):
        hours = step / 2
        resting = 58 + step % 5 + day % 3
        value = resting + (15 if hours < 16 else 0) + (45 if 4 <= hours < 5 else 0)
        instantaneous.append(instant("HEART_RATE", hours, value, "BEATS_PER_MINUTE"))
    for hours in range(16, 24):
        instantaneous += [
            instant(
                "HEART_RATE_VARIABILITY_SDNN",
                hours,
                45 + hours % 6 + day,
                "MILLISECOND",
            ),
            instant("RESPIRATORY_RATE", hours, 14 + hours % 3, "BREATHS_PER_MINUTE"),
        ]
    for hours in (6, 12, 23):
        instantaneous.append(
            instant("RESTING_HEART_RATE", hours, 57 + day % 4, "BEATS_PER_MINUTE")
        )
        instantaneous.append(
            instant("WALKING_HEART_RATE", hours, 92 + day % 5, "BEATS_PER_MINUTE")
        )
    for hours in range(0, 24, 2):
        cumulative.append(total("BASAL_ENERGY_BURNED", hours, 130, "KILOCALORIE"))
        if hours < 16:
            steps = 600 + 100 * (hours // 2) + 40 * day
            cumulative += [
                total("STEPS", hours, steps, "COUNT"),
                total("DISTANCE_WALKING_RUNNING", hours, steps * 0.75, "METER"),
                total("ACTIVE_ENERGY_BURNED", hours, steps * 0.04, "KILOCALORIE"),
                total("FLIGHTS_CLIMBED", hours, 1 + hours % 3, "COUNT"),
            ]
    durations = [
        duration("WORKOUT_ELAPSED_TIME", 4, 45),
        duration("EXERCISE_TIME", 4, 40 + day),
        duration("SLEEP_IN_BED", 16, 465),
        duration("SLEEP_ASLEEP", 16.25, 420),
    ]
    # The panels use two naming schemes for REM and deep sleep; the mapper accepts both.
    for kind, hours, minutes in (
        ("SLEEP_LIGHT", 16.25, 120),
        ("SLEEP_DEEP", 18.25, 90),
        ("SLEEP_ASLEEP_DEEP", 18.25, 90),
        ("SLEEP_AWAKE", 19.75, 15),
        ("SLEEP_REM", 20, 100),
        ("SLEEP_ASLEEP_REM", 20, 100),
        ("SLEEP_LIGHT", 21.75, 110),
    ):
        durations.append(duration(kind, hours, minutes))
    return {
        "instantaneous": instantaneous,
        "cumulative": cumulative,
        "duration": durations,
    }


async def upload(api, case, patient, measurements, begin, end):
    payload = {
        "deviceInfo": {"platform": "iOS", "deviceId": "fixture-installation"},
        "batchInfo": {
            "collectionStart": begin.isoformat(),
            "collectionEnd": end.isoformat(),
            "lastSendTime": None,
        },
        "measurements": measurements,
        "sourceName": "Synthetic readings",
        "timestamp": end.isoformat(),
    }
    reply = await api.post(
        "/ingest",
        headers={"Authorization": f"Bearer {token(case, patient)}"},
        json=payload,
    )
    reply.raise_for_status()
    return reply.json()["acceptanceId"]


async def confirmed(api, case, patient, acceptance):
    headers = {"Authorization": f"Bearer {token(case, patient)}"}
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        reply = await api.get(f"/ingest/{acceptance}", headers=headers)
        reply.raise_for_status()
        current = reply.json()
        if current["rejectedCount"]:
            raise AssertionError(f"Upload rejected: {current}")
        if current["storedConfirmedCount"] == current["recordCount"]:
            return
        await asyncio.sleep(1)
    raise AssertionError(f"Upload was not confirmed: {current}")


async def main():
    patient, case, actor = (
        os.environ[f"FIXTURE_{name}"] for name in ("PATIENT", "CASE", "ACTOR")
    )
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
        now = datetime.now(UTC).replace(microsecond=0)
        acceptances = []
        for day in range(DAYS):
            end = now - timedelta(days=day)
            begin = end - timedelta(days=1)
            measurements = day_measurements(begin, day)
            acceptances.append(
                await upload(api, case, patient, measurements, begin, end)
            )
        for acceptance in acceptances:
            await confirmed(api, case, patient, acceptance)
    print("Dashboard seed loaded")


if __name__ == "__main__":
    asyncio.run(main())
