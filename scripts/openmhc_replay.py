#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow>=15", "numpy>=1.26"]
# ///
"""Replay OpenMHC-XS hourly trajectories into Wearables cases through POST /ingest.

Each OpenMHC participant becomes one db_lord patient with one ONGOING case. Its
hourly readings are sent as `wearables-numeric/1` batches, exactly like the
mobile app would send them, so they pass the archive, mapper and Telegraf path.

OpenMHC is licensed for single-person, non-commercial research use and may not
be redistributed (Stanford OpenMHC Research Use Agreement, sections 3-5). This
script therefore holds no data. Keep the dataset, the state file and any
`plan` output outside the repository, and replay only into a stack whose
users are covered by that agreement.

Input: two datasets of the OpenMHC-XS release (see OpenMHC `DATASET.md`):
  --data         extracted `hourly_trajectory` (one record per participant with
                 `user_id`, `values` (T, 19), `timestamps`, `channel_names`);
                 used to pick participants, and as a fallback source.
  --minute-data  `daily_hf` (one row per participant-day, values (19, 1440) at
                 minute resolution), as a folder or straight from
                 daily_hf_xs.tar.gz, streamed so it is never unpacked (15 GB).
                 Recommended: every value is then computed from minutes.

Commands (run with `uv run scripts/openmhc_replay.py ...`):
  inspect   Show the dataset structure. Prints no participant IDs or values;
            --units adds per-channel medians (keep that output local).
  plan      Convert participants to upload batches and write them to --out.
  ingest    Upload the batches. With --case-token-file (the usual route), into
            cases made in the web portal, one case token per participant.
            Otherwise it creates patients/cases in db_lord itself and needs
            IMPORT_JWT_SECRET (import service JWT_SECRET) and
            DB_LORD_OPERATOR_TOKEN (db_lord LEGACY_OPERATOR_TOKEN).

Channel mapping (public channel definitions from OpenMHC hf_config.py), per hour:
  watch/iphone steps     -> cumulative STEPS (watch value preferred per hour)
  watch/iphone distance  -> cumulative DISTANCE_WALKING_RUNNING (same rule)
  iphone flights         -> cumulative FLIGHTS_CLIMBED
  watch active energy    -> cumulative ACTIVE_ENERGY_BURNED in cal (mapper converts to kcal)
  watch heart rate       -> instantaneous HEART_RATE in bpm (mean of measured minutes)
  sleep asleep / in bed  -> duration SLEEP_ASLEEP / SLEEP_IN_BED (runs of flagged minutes)
  ten workout channels   -> duration EXERCISE_TIME (runs with any workout; the
                            HealthKit activity types are kept in an extra field)

Format notes, checked against the OpenMHC-XS release v1.2 (2026-12-04); the
public docs say otherwise for the first three:
  - Heart rate per minute is in beats per second (HealthKit count/s), although
    the channel unit reads "bpm"; unmeasured minutes are stored as 0.
  - hourly_trajectory heart rate is the mean over all minutes including those
    zeros, so it is unusable; the hourly-only fallback leaves heart rate out.
  - hourly_trajectory active energy is the mean cal/min of the hour, not the
    sum; the fallback multiplies it by 60. Steps and distance are hourly sums.

Known limits: without --minute-data, sleep and workout runs use hourly flags
and overstate length (an hour counts when any minute was flagged). OpenMHC
times carry no time zone; --utc-offset-minutes declares one for all of them.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import sys
import tarfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

CONTRACT = "wearables-numeric/1"
SOURCE_PLATFORM = "openmhc"
SOURCE_NAME = "OpenMHC-XS"
# Fixed namespace so a participant always maps to the same db_lord charite_id per run label.
PATIENT_NAMESPACE = uuid.UUID("6f1b3f5e-1c9a-4f43-9a5e-0e6c2d0b7a11")
HOUR = timedelta(hours=1)

# Public channel order, OpenMHC src/data/processing/hf_config.py.
CHANNEL_NAMES = [
    "hk_iphone:HKQuantityTypeIdentifierStepCount",
    "hk_iphone:HKQuantityTypeIdentifierDistanceWalkingRunning",
    "hk_iphone:HKQuantityTypeIdentifierFlightsClimbed",
    "hk_watch:HKQuantityTypeIdentifierStepCount",
    "hk_watch:HKQuantityTypeIdentifierDistanceWalkingRunning",
    "hk_watch:HKQuantityTypeIdentifierHeartRate",
    "hk_watch:HKQuantityTypeIdentifierActiveEnergyBurned",
    "sleep:asleep",
    "sleep:inbed",
    "workout:HKWorkoutActivityTypeWalking",
    "workout:HKWorkoutActivityTypeCycling",
    "workout:HKWorkoutActivityTypeRunning",
    "workout:HKWorkoutActivityTypeOther",
    "workout:HKWorkoutActivityTypeMixedMetabolicCardioTraining",
    "workout:HKWorkoutActivityTypeTraditionalStrengthTraining",
    "workout:HKWorkoutActivityTypeElliptical",
    "workout:HKWorkoutActivityTypeHighIntensityIntervalTraining",
    "workout:HKWorkoutActivityTypeFunctionalStrengthTraining",
    "workout:HKWorkoutActivityTypeYoga",
]
IPHONE_STEPS, IPHONE_DISTANCE, IPHONE_FLIGHTS = 0, 1, 2
WATCH_STEPS, WATCH_DISTANCE, WATCH_HR, WATCH_ENERGY = 3, 4, 5, 6
SLEEP_ASLEEP, SLEEP_INBED = 7, 8
WORKOUTS = range(9, 19)


@dataclass
class Participant:
    user_id: str
    times: list[datetime]  # naive hour starts, as published
    values: list[list[float]]  # (T, 19), NaN = missing


# ---------------------------------------------------------------------------
# Reading the dataset
# ---------------------------------------------------------------------------


def _arrow_tables(data_dir: Path):
    import pyarrow as pa
    import pyarrow.ipc as ipc

    files = sorted(data_dir.rglob("*.arrow"))
    if not files:
        sys.exit(f"No .arrow files under {data_dir}; point --data at the extracted hourly_trajectory dataset")
    for path in files:
        with pa.memory_map(str(path)) as source:
            try:
                yield ipc.open_stream(source).read_all()
            except pa.ArrowInvalid:
                yield ipc.open_file(source).read_all()


def _naive(value) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else value.astimezone(UTC).replace(tzinfo=None)
    return datetime.fromisoformat(str(value).replace("Z", "")).replace(tzinfo=None)


def _orient(values: list, n_times: int) -> list[list[float]]:
    """Return values as (T, 19) whichever way the release stores them."""
    if len(values) == n_times and all(len(row) == len(CHANNEL_NAMES) for row in values):
        rows = values
    elif len(values) == len(CHANNEL_NAMES) and all(len(col) == n_times for col in values):
        rows = [list(r) for r in zip(*values, strict=True)]
    else:
        raise ValueError("values do not have shape (T, 19) or (19, T)")
    return [[math.nan if v is None else float(v) for v in row] for row in rows]


def load_participants(data_dir: Path, wanted: set[str] | None = None) -> Iterable[Participant]:
    for table in _arrow_tables(data_dir):
        missing = {"user_id", "values", "timestamps"} - set(table.column_names)
        if missing:
            sys.exit(f"Dataset lacks columns {sorted(missing)}; expected the hourly_trajectory release")
        user_ids = table.column("user_id").to_pylist()
        for index, user_id in enumerate(user_ids):
            if wanted is not None and str(user_id) not in wanted:
                continue
            row = table.slice(index, 1).to_pylist()[0]
            names = row.get("channel_names")
            if names and list(names) != CHANNEL_NAMES:
                raise ValueError("Channel order differs from the published OpenMHC order")
            times = [_naive(t) for t in row["timestamps"]]
            yield Participant(str(user_id), times, _orient(row["values"], len(times)))


def _flat_values(table, index: int):
    import pyarrow as pa

    column = table.slice(index, 1).column("values").combine_chunks()
    if isinstance(column, pa.ExtensionArray):  # Hugging Face Array2D
        column = column.storage
    while (
        pa.types.is_list(column.type) or pa.types.is_large_list(column.type) or pa.types.is_fixed_size_list(column.type)
    ):
        column = column.flatten()
    return column


def observed_counts(data_dir: Path, last_days: int | None = None) -> dict[str, int]:
    """Nonzero values per participant (in the last `last_days` days, if given), computed in Arrow."""
    import pyarrow.compute as pc

    counts = {}
    channels = len(CHANNEL_NAMES)
    for table in _arrow_tables(data_dir):
        for index, user_id in enumerate(table.column("user_id").to_pylist()):
            flat = _flat_values(table, index)
            if last_days and len(flat) % channels == 0:
                # Records are (T, 19), oldest hour first, so the window is the tail of the flat array.
                window = last_days * 24 * channels
                flat = flat.slice(max(0, len(flat) - window))
            counts[str(user_id)] = pc.sum(pc.greater(flat, 0)).as_py() or 0
    return counts


# ---------------------------------------------------------------------------
# Conversion to the ingest contract
# ---------------------------------------------------------------------------


def _iso(moment: datetime, offset: timezone) -> str:
    return moment.replace(tzinfo=offset).isoformat()


def _finite(value: float) -> bool:
    return value is not None and not math.isnan(value)


def _preferred(row: Sequence[float], watch: int, iphone: int) -> tuple[float, str] | None:
    if _finite(row[watch]):
        return row[watch], "apple-watch"
    if _finite(row[iphone]):
        return row[iphone], "iphone"
    return None


def _runs(times: Sequence[datetime], active: Sequence[bool | None]) -> Iterable[tuple[int, int]]:
    """Yield [first, last] indices of consecutive active hours; gaps and missing hours end a run."""
    start = None
    for i, flag in enumerate(active):
        if flag and start is not None and times[i] - times[i - 1] != HOUR:
            yield start, i - 1
            start = None
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            yield start, i - 1
            start = None
    if start is not None:
        yield start, len(active) - 1


def _workout_types(flags_by_channel: Iterable[tuple[int, bool]]) -> dict:
    names = sorted({CHANNEL_NAMES[c].split(":", 1)[1] for c, active in flags_by_channel if active})
    return {"workoutActivityTypes": ",".join(names)}


def hourly_runs(p: Participant) -> dict:
    """Sleep and workout intervals from hourly flags (an hour counts when any minute was flagged)."""
    extra = {"aggregation": "hourly-flag-run"}

    def runs(flags, details=None):
        return [
            (p.times[a], p.times[b] + HOUR, {**extra, **(details(a, b) if details else {})})
            for a, b in _runs(p.times, flags)
        ]

    def workouts(a, b):
        return _workout_types((c, any(row[c] == 1 for row in p.values[a : b + 1])) for c in WORKOUTS)

    return {
        "SLEEP_ASLEEP": runs([row[SLEEP_ASLEEP] == 1 for row in p.values]),
        "SLEEP_IN_BED": runs([row[SLEEP_INBED] == 1 for row in p.values]),
        "EXERCISE_TIME": runs([any(row[c] == 1 for c in WORKOUTS) for row in p.values], workouts),
    }


def minute_runs(times, values) -> dict:
    """Sleep and workout intervals from minute-level flags. `times` are minute starts, `values` (T, 19)."""
    import numpy as np

    stamps = np.asarray(times, dtype="datetime64[m]")
    contiguous = np.diff(stamps) == np.timedelta64(1, "m")
    extra = {"aggregation": "minute-flag-run"}

    def runs(active, details=None):
        active = np.asarray(active, dtype=bool)
        before = np.concatenate(([False], active[:-1] & contiguous))
        after = np.concatenate((active[1:] & contiguous, [False]))
        starts = np.flatnonzero(active & ~before)
        ends = np.flatnonzero(active & ~after)
        return [
            (stamps[a].item(), stamps[b].item() + timedelta(minutes=1), {**extra, **(details(a, b) if details else {})})
            for a, b in zip(starts.tolist(), ends.tolist(), strict=True)
        ]

    flags = values == 1  # NaN compares False, so missing minutes end a run
    workout_flags = flags[:, list(WORKOUTS)]

    def workouts(a, b):
        return _workout_types(zip(WORKOUTS, workout_flags[a : b + 1].any(axis=0).tolist(), strict=True))

    return {
        "SLEEP_ASLEEP": runs(flags[:, SLEEP_ASLEEP]),
        "SLEEP_IN_BED": runs(flags[:, SLEEP_INBED]),
        "EXERCISE_TIME": runs(workout_flags.any(axis=1), workouts),
    }


def _record_batches(source: Path):
    """Record batches from an extracted dataset folder, or streamed from its .tar.gz without unpacking it."""
    import pyarrow.ipc as ipc

    if source.is_dir():
        for table in _arrow_tables(source):
            yield from table.to_batches()
        return
    with tarfile.open(source, "r|gz") as tar:
        for member in tar:
            if member.name.endswith(".arrow"):
                yield from ipc.open_stream(tar.extractfile(member))


HR_PER_SECOND_TO_BPM = 60.0  # minute heart rate is count/s (see the format notes above)
SUMMED = (IPHONE_STEPS, IPHONE_DISTANCE, IPHONE_FLIGHTS, WATCH_STEPS, WATCH_DISTANCE, WATCH_ENERGY)


def hourly_from_minutes(user_id: str, stamps, values) -> Participant:
    """Hourly values from whole days of minutes: sums for counts and energy, bpm for heart rate."""
    import numpy as np

    by_hour = values.reshape(-1, 60, len(CHANNEL_NAMES))
    observed = np.isfinite(by_hour).any(axis=1)
    hourly = np.full(by_hour.shape[::2], np.nan)
    for c in SUMMED:
        hourly[:, c] = np.where(observed[:, c], np.nansum(by_hour[:, :, c], axis=1), np.nan)
    rate = by_hour[:, :, WATCH_HR]
    measured = np.isfinite(rate) & (rate > 0)  # zero means the watch did not measure that minute
    count = measured.sum(axis=1)
    total = np.where(measured, rate, 0).sum(axis=1)
    hourly[:, WATCH_HR] = np.where(count > 0, total / np.maximum(count, 1) * HR_PER_SECOND_TO_BPM, np.nan)
    times = [t.item() for t in stamps[::60]]
    return Participant(user_id, times, hourly.tolist())


def load_minute_data(
    source: Path, user_ids: set[str], keep_days: int | None = None
) -> dict[str, tuple[Participant, dict]]:
    """Per participant: hourly values and sleep/workout runs, all computed from the daily_hf minutes.

    daily_hf holds one row per participant-day with values (19, 1440). It is read batch by batch (also
    straight from daily_hf_xs.tar.gz), and only the selected participants are kept in memory. With
    `keep_days`, only each participant's newest keep_days + 2 days are kept (prepare() makes the exact
    cut), so memory stays bounded for many multi-year participants.
    """
    import heapq

    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    shape = len(CHANNEL_NAMES), 1440
    days: dict[str, dict] = {u: {} for u in user_ids}
    oldest: dict[str, list] = {u: [] for u in user_ids}  # min-heap of kept days per participant
    limit = keep_days + 2 if keep_days else None
    wanted = pa.array(sorted(user_ids))
    for batch in _record_batches(source):
        rows = batch.filter(pc.is_in(batch.column("user_id"), value_set=wanted))
        if rows.num_rows == 0:
            continue
        table = pa.Table.from_batches([rows])
        for index in range(rows.num_rows):
            names = table.column("channel_names")[index].as_py() if "channel_names" in table.column_names else None
            if names and list(names) != CHANNEL_NAMES:
                raise ValueError("Channel order differs from the published OpenMHC order")
            flat = _flat_values(table, index).to_numpy(zero_copy_only=False).astype("float32")
            if flat.size != shape[0] * shape[1]:
                raise ValueError("daily_hf values do not have shape (19, 1440)")
            day = np.datetime64(str(table.column("date")[index].as_py())[:10], "m")
            user = str(table.column("user_id")[index].as_py())
            if day not in days[user]:
                heapq.heappush(oldest[user], day)
            days[user][day] = flat.reshape(shape).T
            if limit and len(days[user]) > limit:
                del days[user][heapq.heappop(oldest[user])]
    result = {}
    for user, by_day in days.items():
        if not by_day:
            raise SystemExit("A selected participant is missing from the minute-level dataset")
        items = sorted(by_day.items(), key=lambda item: item[0])
        stamps = np.concatenate([day + np.arange(1440, dtype="timedelta64[m]") for day, _ in items])
        values = np.concatenate([v for _, v in items]).astype("float64")
        result[user] = hourly_from_minutes(user, stamps, values), minute_runs(stamps, values)
    return result


def convert(
    p: Participant,
    offset: timezone,
    energy_unit: str = "CALORIE",
    shift: timedelta = timedelta(),
    runs: dict | None = None,
    from_minutes: bool = False,
):
    """Return the readings of one participant per ingest category.

    `runs` holds sleep and workout intervals ({type: [(start, end, extra fields)]}); by default they come
    from the hourly flags. With `from_minutes`, `p` comes from hourly_from_minutes(); otherwise it is a
    hourly_trajectory record, whose energy is a per-minute mean and whose heart rate is unusable.
    """
    energy_factor = 1.0 if from_minutes else 60.0
    times = [t + shift for t in p.times]
    instantaneous, cumulative, duration = [], [], []

    def add_cumulative(kind, unit, value, device, i):
        if value is None or value <= 0:
            return
        start = _iso(times[i], offset)
        cumulative.append(
            {
                "sourceRecordId": f"{kind}:{start}",
                "sourceDeviceId": device,
                "type": kind,
                "value": float(value),
                "unit": unit,
                "periodStart": start,
                "periodEnd": _iso(times[i] + HOUR, offset),
                "duration": 3600,
                "aggregation": "hourly-sum",
            }
        )

    for i, row in enumerate(p.values):
        steps = _preferred(row, WATCH_STEPS, IPHONE_STEPS)
        if steps:
            add_cumulative("STEPS", "COUNT", steps[0], steps[1], i)
        distance = _preferred(row, WATCH_DISTANCE, IPHONE_DISTANCE)
        if distance:
            add_cumulative("DISTANCE_WALKING_RUNNING", "METER", distance[0], distance[1], i)
        if _finite(row[IPHONE_FLIGHTS]):
            add_cumulative("FLIGHTS_CLIMBED", "COUNT", row[IPHONE_FLIGHTS], "iphone", i)
        if _finite(row[WATCH_ENERGY]):
            add_cumulative("ACTIVE_ENERGY_BURNED", energy_unit, row[WATCH_ENERGY] * energy_factor, "apple-watch", i)
        if from_minutes and _finite(row[WATCH_HR]) and row[WATCH_HR] > 0:
            stamp = _iso(times[i], offset)
            instantaneous.append(
                {
                    "sourceRecordId": f"HEART_RATE:{stamp}",
                    "sourceDeviceId": "apple-watch",
                    "type": "HEART_RATE",
                    "value": float(row[WATCH_HR]),
                    "unit": "BEATS_PER_MINUTE",
                    "timestamp": stamp,
                    "aggregation": "hourly-mean-of-measured-minutes",
                }
            )

    for kind, items in (runs if runs is not None else hourly_runs(p)).items():
        for start, end, extra in items:
            start, end = start + shift, end + shift
            minutes = (end - start) / timedelta(minutes=1)
            duration.append(
                {
                    "sourceRecordId": f"{kind}:{_iso(start, offset)}",
                    "type": kind,
                    "value": minutes,
                    "unit": "MINUTE",
                    "startTime": _iso(start, offset),
                    "endTime": _iso(end, offset),
                    "durationMinutes": minutes,
                    **extra,
                }
            )
    return {"instantaneous": instantaneous, "cumulative": cumulative, "duration": duration}


def _reading_start(category: str, reading: dict) -> str:
    return reading[{"instantaneous": "timestamp", "cumulative": "periodStart", "duration": "startTime"}[category]]


def _reading_end(category: str, reading: dict) -> str:
    return reading[{"instantaneous": "timestamp", "cumulative": "periodEnd", "duration": "endTime"}[category]]


def batches(readings: dict, run_label: str, max_readings: int = 500, max_bytes: int = 400_000) -> list[bytes]:
    """Split readings into upload bodies. Bodies are deterministic, so a rerun reuses its receipts."""
    flat = sorted(
        ((category, r) for category, items in readings.items() for r in items),
        key=lambda item: (_reading_start(*item), item[0], item[1]["type"]),
    )
    bodies, chunk = [], []

    def body(items):
        measurements = {"instantaneous": [], "cumulative": [], "duration": []}
        for category, reading in items:
            measurements[category].append(reading)
        start = min(_reading_start(c, r) for c, r in items)
        end = max(_reading_end(c, r) for c, r in items)
        return json.dumps(
            {
                "contractVersion": CONTRACT,
                "sourceId": f"openmhc-xs/{run_label}",
                "deviceInfo": {"platform": "iOS", "deviceId": "openmhc-replay"},
                "batchInfo": {"collectionStart": start, "collectionEnd": end},
                "measurements": measurements,
                "sourceName": SOURCE_NAME,
                "sourcePlatform": SOURCE_PLATFORM,
                "timestamp": end,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()

    for item in flat:
        chunk.append(item)
        if len(chunk) >= max_readings or len(body(chunk)) > max_bytes:
            if len(chunk) > 1 and len(body(chunk)) > max_bytes:
                chunk.pop()
                bodies.append(body(chunk))
                chunk = [item]
            else:
                bodies.append(body(chunk))
                chunk = []
    if chunk:
        bodies.append(body(chunk))
    return bodies


def summarize(readings: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for items in readings.values():
        for r in items:
            counts[r["type"]] = counts.get(r["type"], 0) + 1
    return dict(sorted(counts.items()))


# ---------------------------------------------------------------------------
# Platform access
# ---------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def mint_case_token(case_id: str, patient_id: str, secret: str, issuer: str, ttl: timedelta) -> str:
    """HS256 case-verification JWT with the claims tokenService.ts issues and security.py checks."""
    now = int(time.time())
    claims = {
        "caseId": case_id,
        "patientId": patient_id,
        "type": "case-verification",
        "iss": issuer,
        "sub": case_id,
        "iat": now,
        "exp": now + int(ttl.total_seconds()),
    }
    signing_input = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + "." + _b64(json.dumps(claims).encode())
    signature = hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return signing_input + "." + _b64(signature)


def http(
    method: str,
    url: str,
    body: bytes | None = None,
    token: str | None = None,
    attempts: int = 4,
    extra_headers: dict[str, str] | None = None,
):
    headers = {"Content-Type": "application/json", "Accept": "application/json", **(extra_headers or {})}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(attempts):
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode()
                return response.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as error:
            retryable = error.code in (429, 503) and attempt < attempts - 1
            if not retryable:
                detail = error.read().decode(errors="replace")[:300]
                raise RuntimeError(f"{method} {url} -> {error.code}: {detail}") from None
            time.sleep(int(error.headers.get("Retry-After", "0") or 0) or 2 ** (attempt + 1))
        except urllib.error.URLError:
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** (attempt + 1))
    raise RuntimeError("unreachable")


def _items(body):
    return body["items"] if isinstance(body, dict) and "items" in body else body


def ensure_case(db_lord: str, user_id: str, run_label: str, operator_token: str) -> tuple[str, str]:
    """Return (patient_id, case_id), creating them on first use.

    db_lord's /patients and /cases routes require its LEGACY_OPERATOR_TOKEN (see legacy_boundary.py).
    """
    auth = {"X-Legacy-Operator-Token": operator_token}
    charite_id = str(uuid.uuid5(PATIENT_NAMESPACE, f"openmhc-xs/{run_label}/{user_id}"))
    _, found = http("GET", f"{db_lord}/patients/?charite_id={charite_id}", extra_headers=auth)
    patients = _items(found) or []
    if patients:
        patient_id = patients[0]["id"]
    else:
        alias = hashlib.sha256(f"{run_label}/{user_id}".encode()).hexdigest()[:8]
        _, patient = http(
            "POST",
            f"{db_lord}/patients/",
            json.dumps({"charite_id": charite_id, "name": f"OpenMHC-XS {run_label} {alias}"}).encode(),
            extra_headers=auth,
        )
        patient_id = patient["id"]
    _, cases = http("GET", f"{db_lord}/patients/{patient_id}/cases", extra_headers=auth)
    open_cases = [c for c in (_items(cases) or []) if c["status"] in ("ONGOING", "PLANNED")]
    if open_cases:
        return patient_id, open_cases[0]["id"]
    _, case = http(
        "POST",
        f"{db_lord}/cases/",
        json.dumps({"status": "ONGOING", "patient_id": patient_id}).encode(),
        extra_headers=auth,
    )
    return patient_id, case["id"]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def select(args) -> list[Participant]:
    data = Path(args.data).expanduser()
    if args.participant:
        chosen = list(load_participants(data, set(args.participant)))
        if len(chosen) != len(set(args.participant)):
            sys.exit("Some --participant IDs are not in the dataset")
        return chosen
    # Deterministic sample: the participants with the most data in the replayed window.
    counts = observed_counts(data, args.max_days)
    ranked = sorted(counts, key=lambda user_id: (-counts[user_id], user_id))
    ranked = ranked[args.offset : args.offset + args.sample]
    by_id = {p.user_id: p for p in load_participants(data, set(ranked))}
    return [by_id[user_id] for user_id in ranked]


def minute_data_for(args, chosen: list[Participant]) -> dict:
    if not args.minute_data:
        return {}
    return load_minute_data(Path(args.minute_data).expanduser(), {p.user_id for p in chosen}, args.max_days)


def prepare(args, source: tuple[Participant, dict | None]):
    p, runs = source
    from_minutes = runs is not None
    offset = timezone(timedelta(minutes=args.utc_offset_minutes))
    shift = timedelta()
    if args.shift_end_to:
        shift = timedelta(days=(date.fromisoformat(args.shift_end_to) - max(p.times).date()).days)
    if args.max_days and p.times:
        cutoff = max(p.times) - timedelta(days=args.max_days)
        keep = [i for i, t in enumerate(p.times) if t > cutoff]
        p = Participant(p.user_id, [p.times[i] for i in keep], [p.values[i] for i in keep])
        if runs is not None:
            runs = {kind: [r for r in items if r[0] > cutoff] for kind, items in runs.items()}
    readings = convert(p, offset, args.energy_unit, shift, runs, from_minutes)
    return readings, batches(readings, args.run_label, args.max_readings)


def cmd_inspect(args):
    data = Path(args.data).expanduser()
    tables = list(_arrow_tables(data))
    print(f"arrow tables: {len(tables)}; records: {sum(t.num_rows for t in tables)}")
    print(f"columns: {tables[0].schema}")
    first = next(load_participants(data))
    print(
        f"one record: {len(first.times)} hourly steps x {len(first.values[0])} channels; "
        f"hour spacing ok: {all(b - a == HOUR for a, b in zip(first.times, first.times[1:], strict=False))}"
    )
    if args.units:
        # Median of observed hourly values per channel over a few records, to check units such as
        # active energy (public spec: cal per minute, summed per hour). Local output only.
        observed: list[list[float]] = [[] for _ in CHANNEL_NAMES]
        for n, p in enumerate(load_participants(data)):
            if n == args.units:
                break
            for row in p.values:
                for c, v in enumerate(row):
                    if _finite(v) and v > 0:
                        observed[c].append(v)
        for name, vals in zip(CHANNEL_NAMES, observed, strict=True):
            vals.sort()
            median = f"{vals[len(vals) // 2]:.4g}" if vals else "-"
            print(f"  {name:62s} median of nonzero hours: {median}")


def cmd_plan(args):
    out = Path(args.out).expanduser()
    _refuse_inside_repo(out)
    out.mkdir(parents=True, exist_ok=True)
    chosen = select(args)
    minute = minute_data_for(args, chosen)
    for n, p in enumerate(chosen, 1):
        readings, bodies = prepare(args, minute.get(p.user_id, (p, None)))
        folder = out / f"participant-{n}"
        folder.mkdir(exist_ok=True)
        for i, body in enumerate(bodies):
            (folder / f"batch-{i:04d}.json").write_bytes(body)
        print(f"participant-{n}: {len(bodies)} batches, readings per type {summarize(readings)}")
    print(f"written to {out}")


def read_case_tokens(path: Path) -> list[tuple[str, str, str]]:
    """(token, case_id, patient_id) per non-empty line: case tokens issued by the portal (BFF).

    The payload is only decoded here to label the cases; the import service verifies each token.
    """
    result = []
    for line in path.read_text().splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        try:
            payload = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            if claims.get("type") != "case-verification":
                raise ValueError
            if claims.get("exp") and claims["exp"] < time.time() + 600:
                sys.exit("A case token in the token file expires within 10 minutes; create a fresh one")
            result.append((token, str(claims["caseId"]), str(claims["patientId"])))
        except (IndexError, KeyError, ValueError):
            sys.exit("The token file must hold one portal case token (JWT) per line")
    return result


def cmd_ingest(args):
    state_path = Path(args.state).expanduser()
    _refuse_inside_repo(state_path)
    portal = read_case_tokens(Path(args.case_token_file).expanduser()) if args.case_token_file else None
    if portal is None:
        secret = os.environ.get("IMPORT_JWT_SECRET")
        if not secret:
            sys.exit("Set IMPORT_JWT_SECRET to the import service's JWT_SECRET of the target stack")
        operator_token = os.environ.get("DB_LORD_OPERATOR_TOKEN")
        if not operator_token:
            sys.exit("Set DB_LORD_OPERATOR_TOKEN to db_lord's LEGACY_OPERATOR_TOKEN of the target stack")
        if not args.db_lord_url:
            sys.exit("--db-lord-url is required without --case-token-file")
    elif not args.participant:
        args.sample = len(portal)
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    chosen = select(args)
    if portal is not None and len(portal) != len(chosen):
        sys.exit(f"{len(portal)} case tokens for {len(chosen)} participants; give one token per participant")
    minute = minute_data_for(args, chosen)
    for n, p in enumerate(chosen, 1):
        done = state.get(p.user_id, {})
        if done.get("runLabel") == args.run_label and done.get("acceptanceIds"):
            print(f"participant-{n}: already uploaded as case {done['caseId']} (run label {args.run_label}), skipped")
            continue
        readings, bodies = prepare(args, minute.get(p.user_id, (p, None)))
        if portal is not None:
            token, case_id, patient_id = portal[n - 1]
        else:
            patient_id, case_id = ensure_case(args.db_lord_url.rstrip("/"), p.user_id, args.run_label, operator_token)
            token = mint_case_token(case_id, patient_id, secret, args.jwt_issuer, timedelta(hours=6))
        receipts = []
        for body in bodies:
            _, receipt = http("POST", f"{args.ingest_url.rstrip('/')}/ingest", body, token)
            receipts.append(receipt["acceptanceId"])
        state[p.user_id] = {
            "runLabel": args.run_label,
            "patientId": patient_id,
            "caseId": case_id,
            "acceptanceIds": receipts,
        }
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2))
        print(f"participant-{n}: case {case_id}, {len(receipts)} uploads accepted, {summarize(readings)}")
        if args.verify_seconds:
            verify(args.ingest_url.rstrip("/"), token, receipts, args.verify_seconds)
    print(f"state (participant -> case) kept in {state_path}")


def verify(ingest_url: str, token: str, receipts: list[str], timeout: int):
    deadline = time.monotonic() + timeout
    final = {"storage-observed", "rejected", "partially-rejected", "needs-review", "blocked"}
    while True:
        try:
            states = [http("GET", f"{ingest_url}/ingest/{a}", token=token)[1] for a in receipts]
        except RuntimeError as error:
            if "archive is unconfigured" not in str(error):
                raise
            # Without its PostgreSQL archive the service forwards uploads straight to Kafka and keeps no status.
            print("  processing: not trackable (import service runs without upload archive; check storage directly)")
            return
        pending = [s for s in states if s.get("processingState") not in final]
        if not pending or time.monotonic() > deadline:
            break
        time.sleep(5)
    tally: dict[str, int] = {}
    for s in states:
        tally[s.get("processingState", "?")] = tally.get(s.get("processingState", "?"), 0) + 1
    totals = {
        k: sum(s.get(k, 0) for s in states)
        for k in ("recordCount", "storedConfirmedCount", "rejectedCount", "conflictCount", "blockedCount")
    }
    print(f"  processing: {tally}; {totals}")


def _refuse_inside_repo(path: Path):
    repo = Path(__file__).resolve().parents[1]
    resolved = path.resolve()
    if resolved == repo or repo in resolved.parents:
        sys.exit(f"Refusing to write OpenMHC-derived files inside the repository: {resolved}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, needs_selection=True):
        p.add_argument("--data", required=True, help="extracted hourly_trajectory dataset directory")
        if needs_selection:
            p.add_argument("--participant", action="append", help="OpenMHC user_id to replay (repeatable)")
            p.add_argument("--sample", type=int, default=2, help="else replay the N participants with most data")
            p.add_argument(
                "--offset", type=int, default=0, help="skip the first N of that ranking (e.g. 50 for the next batch)"
            )
            p.add_argument(
                "--run-label", default="v1", help="new label = fresh patients/cases (accepted records are immutable)"
            )
            p.add_argument("--utc-offset-minutes", type=int, default=0, help="offset declared for the zone-less times")
            p.add_argument(
                "--energy-unit", default="CALORIE", help="unit of the active-energy channel (public spec: cal)"
            )
            p.add_argument(
                "--shift-end-to", help="move each participant's timeline so it ends on this date (YYYY-MM-DD)"
            )
            p.add_argument("--max-days", type=int, help="only the last N days per participant")
            p.add_argument(
                "--minute-data", help="daily_hf folder or daily_hf_xs.tar.gz: compute every value from minutes"
            )
            p.add_argument("--max-readings", type=int, default=500, help="readings per upload (service limit 1000)")

    inspect = sub.add_parser("inspect")
    common(inspect, needs_selection=False)
    inspect.add_argument("--units", type=int, default=0, metavar="N", help="also print channel medians over N records")
    plan = sub.add_parser("plan")
    common(plan)
    plan.add_argument("--out", required=True, help="output folder outside the repository")
    ingest = sub.add_parser("ingest")
    common(ingest)
    ingest.add_argument(
        "--case-token-file",
        help="one portal case token per line (cases made in the web portal); then no secrets are needed",
    )
    ingest.add_argument("--db-lord-url", help="db_lord base URL of the target stack (without --case-token-file)")
    ingest.add_argument("--ingest-url", required=True, help="import service base URL of the same stack")
    ingest.add_argument("--jwt-issuer", default="wearables-bff", help="the import service's JWT_ISSUER (gitops value)")
    ingest.add_argument(
        "--state", default="~/_openmhc/replay-state.json", help="participant -> case map (outside the repo)"
    )
    ingest.add_argument("--verify-seconds", type=int, default=120, help="wait for processing results; 0 to skip")

    args = parser.parse_args(argv)
    {"inspect": cmd_inspect, "plan": cmd_plan, "ingest": cmd_ingest}[args.command](args)


if __name__ == "__main__":
    main()
