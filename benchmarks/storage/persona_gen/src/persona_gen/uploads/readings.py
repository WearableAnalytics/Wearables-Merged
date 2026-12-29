"""Observations of one persona as platform readings, repeated for every app sync that sends them."""

import re
from collections import Counter
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

import numpy as np
import pyarrow as pa

from ..timeutil import DAY, HOUR

INSTANTANEOUS, CUMULATIVE, DURATION = CATEGORIES = ("instantaneous", "cumulative", "duration")
PLATFORMS = {"healthkit": "apple-health", "health_connect": "health-connect"}

# Metrics that the app requests (mobile_app/lib/health_data_types.dart) and the platform's mapping can store.
# metric -> (type, category, unit)
_COMMON = {
    "heart_rate": ("HEART_RATE", INSTANTANEOUS, "BEATS_PER_MINUTE"),
    "resting_heart_rate": ("RESTING_HEART_RATE", INSTANTANEOUS, "BEATS_PER_MINUTE"),
    "respiratory_rate": ("RESPIRATORY_RATE", INSTANTANEOUS, "RESPIRATIONS_PER_MINUTE"),
    "oxygen_saturation": ("BLOOD_OXYGEN", INSTANTANEOUS, "PERCENT"),
    "body_mass": ("WEIGHT", INSTANTANEOUS, "KILOGRAM"),
    "body_mass_index": ("BODY_MASS_INDEX", INSTANTANEOUS, "KG_PER_M2"),
    "body_fat": ("BODY_FAT_PERCENTAGE", INSTANTANEOUS, "PERCENT"),
    "steps": ("STEPS", CUMULATIVE, "COUNT"),
    "flights_climbed": ("FLIGHTS_CLIMBED", CUMULATIVE, "COUNT"),
    "active_energy": ("ACTIVE_ENERGY_BURNED", CUMULATIVE, "KILOCALORIE"),
}
METRICS = {
    "healthkit": _COMMON
    | {
        "walking_heart_rate_average": ("WALKING_HEART_RATE", INSTANTANEOUS, "BEATS_PER_MINUTE"),
        "hrv_sdnn": ("HEART_RATE_VARIABILITY_SDNN", INSTANTANEOUS, "MILLISECOND"),
        "distance_walking_running": ("DISTANCE_WALKING_RUNNING", CUMULATIVE, "METER"),
        "distance_cycling": ("DISTANCE_CYCLING", CUMULATIVE, "METER"),
        "basal_energy": ("BASAL_ENERGY_BURNED", CUMULATIVE, "KILOCALORIE"),
        "exercise_time": ("EXERCISE_TIME", DURATION, "MINUTE"),
    },
    "health_connect": _COMMON
    | {
        "hrv_rmssd": ("HEART_RATE_VARIABILITY_RMSSD", INSTANTANEOUS, "MILLISECOND"),
        # Health Connect has one distance type, and the app sends it as a momentary reading.
        "distance_walking_running": ("DISTANCE_DELTA", INSTANTANEOUS, "METER"),
        "distance_cycling": ("DISTANCE_DELTA", INSTANTANEOUS, "METER"),
        # Health Connect stores a rate, not an amount.
        "basal_energy": ("BASAL_METABOLIC_RATE", INSTANTANEOUS, "KILOCALORIE_PER_DAY"),
    },
}
SLEEP = {
    "asleep_core": "SLEEP_LIGHT",
    "asleep_deep": "SLEEP_DEEP",
    "asleep_rem": "SLEEP_REM",
    "asleep_unspecified": "SLEEP_ASLEEP",
    "awake": "SLEEP_AWAKE",
    "in_bed": "SLEEP_IN_BED",
}
WORKOUT = "WORKOUT_ELAPSED_TIME"

_DICT = pa.dictionary(pa.int32(), pa.string())
READING_SCHEMA = pa.schema(
    [
        ("patient_id", _DICT),
        ("sync_time", pa.timestamp("s", tz="UTC")),
        ("resent", pa.bool_()),  # an earlier sync already sent this record
        ("record_id", pa.string()),
        ("category", _DICT),
        ("type", _DICT),
        ("value", pa.float64()),
        ("unit", _DICT),
        ("start", pa.timestamp("ms", tz="UTC")),
        ("end", pa.timestamp("ms", tz="UTC")),  # equals start for instantaneous readings
        ("offset_min", pa.int16()),
        ("activity", _DICT),  # workouts only
        ("source_platform", _DICT),
        ("source_id", _DICT),
        ("source_name", _DICT),
        ("source_device_id", _DICT),
        ("collector_id", _DICT),
    ]
)


@dataclass(frozen=True, slots=True)
class UploadPolicy:
    """When a record is uploaded. ``params/delivery.toml [upload]`` holds the defaults."""

    mode: str  # "app": what the mobile app does today; "complete": every record once, however late it arrives
    healthkit_lookback_hours: float
    initial_days: float
    max_readings: int
    max_body_bytes: int

    def __post_init__(self) -> None:
        if self.mode not in ("app", "complete"):
            raise ValueError(f"Unknown upload mode {self.mode!r}; use 'app' or 'complete'")
        if self.max_readings < 1 or self.max_body_bytes < 1_000:
            raise ValueError("max_readings must be positive and max_body_bytes at least 1000")


def schedule(
    start: np.ndarray,
    created: np.ndarray,
    syncs: np.ndarray,
    healthkit: np.ndarray,
    policy: UploadPolicy,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (record index, sync index) for every upload of every record.

    A record can be read from the first sync after it was written. The app starts with the last
    ``initial_days``. On Android it then asks for everything written since its previous sync. On iOS it
    asks for records that *start* after the previous sync minus the lookback: recent records are sent again
    by the next sync, and records that reach HealthKit later than that are never sent.
    """
    if not syncs.size:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    first = np.searchsorted(syncs, created, side="left")
    last = np.minimum(first, syncs.size - 1)
    if policy.mode == "app":
        reachable = np.searchsorted(syncs, start + policy.healthkit_lookback_hours * HOUR, side="right")
        last = np.where(healthkit, np.minimum(reachable, syncs.size - 1), last)
        too_old = (first == 0) & (start < syncs[0] - policy.initial_days * DAY)
        last = np.where(too_old, -1, last)
    count = np.where(first < syncs.size, np.maximum(last - first + 1, 0), 0)
    record = np.repeat(np.arange(start.size), count)
    position = np.arange(record.size) - np.repeat(np.cumsum(count) - count, count)
    return record, first[record] + position


def millis(column: pa.ChunkedArray) -> np.ndarray:
    """UTC milliseconds as integers."""
    return column.cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64()).to_numpy()


def epoch(column: pa.ChunkedArray) -> np.ndarray:
    """UTC seconds."""
    return millis(column) / 1000


def _objects(column: pa.ChunkedArray) -> np.ndarray:
    return column.cast(pa.string()).to_numpy(zero_copy_only=False)


def _source_id(name: str, device_id: str) -> str:
    if name in ("Apple Watch", "iPhone"):
        return f"com.apple.health.{device_id}"
    return "app." + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def persona_readings(
    patient_id: str, observations: pa.Table, workouts: pa.Table, syncs: np.ndarray, policy: UploadPolicy
) -> tuple[pa.Table, Counter[str]]:
    """Return the persona's readings in upload order, and how many records were left out per reason."""
    skipped: Counter[str] = Counter()
    observations = observations.filter(observations["readable"])
    n = observations.num_rows
    start = np.concatenate([epoch(observations["start"]), epoch(workouts["start"])])
    end = np.concatenate([epoch(observations["end"]), epoch(workouts["end"])])
    created = np.concatenate([epoch(observations["created_at"]), epoch(workouts["created_at"])])
    offset = np.concatenate([observations["start_offset_min"].to_numpy(), workouts["start_offset_min"].to_numpy()])
    value = np.concatenate([observations["value"].to_numpy(), np.zeros(workouts.num_rows)])
    text = {
        name: np.concatenate([_objects(observations[name]), _objects(workouts[name])])
        for name in ("record_id", "platform", "source_name", "device_id")
    }
    model = np.concatenate([_objects(observations["device_model"]), np.full(workouts.num_rows, None, dtype=object)])
    activity = np.concatenate([np.full(n, None, dtype=object), _objects(workouts["activity"])])

    # Every (platform, metric, category) combination maps to one platform type.
    kind = np.full(start.size, None, dtype=object)
    category, unit = kind.copy(), kind.copy()
    metric, detail = _objects(observations["metric"]), _objects(observations["category"])
    for name in np.unique(metric):
        of_metric = metric == name
        for platform in ("healthkit", "health_connect"):
            rows = np.flatnonzero(of_metric & (text["platform"][:n] == platform))
            if not rows.size:
                continue
            if name == "sleep":
                kind[rows] = [SLEEP[c] for c in detail[rows]]
                category[rows], unit[rows] = DURATION, "MINUTE"
            elif name in METRICS[platform]:
                kind[rows], category[rows], unit[rows] = METRICS[platform][name]
                if METRICS[platform][name][0] == "BASAL_METABOLIC_RATE":
                    value[rows] *= DAY / np.maximum(end[rows] - start[rows], 1)
            else:
                skipped[f"metric:{name}"] += rows.size
    kind[n:], category[n:], unit[n:] = WORKOUT, DURATION, "MINUTE"
    lasting = category == DURATION
    value = np.where(lasting, (end - start) / 60.0, value)
    end = np.where(category == INSTANTANEOUS, start, end)

    known = np.flatnonzero(kind != None)  # noqa: E711 - elementwise
    record, sync = schedule(start[known], created[known], syncs, (text["platform"] == "healthkit")[known], policy)
    sent = np.zeros(known.size, dtype=bool)
    sent[record] = True
    pending = created[known] > (syncs[-1] if syncs.size else -np.inf)
    skipped["not yet synced"] = int((~sent & pending).sum())
    skipped["missed by the app"] = int((~sent & ~pending).sum())
    row = known[record]
    resent = np.concatenate([[False], record[1:] == record[:-1]]) if record.size else np.zeros(0, dtype=bool)

    source = np.asarray(
        [_source_id(s, d) for s, d in zip(text["source_name"], text["device_id"], strict=True)], dtype=object
    )
    order = np.lexsort((start[row], source[row].astype(str), sync))
    row, sync, resent = row[order], sync[order], resent[order]
    collector = str(uuid5(NAMESPACE_URL, f"persona-gen/{patient_id}"))
    columns = {
        "patient_id": np.full(row.size, patient_id, dtype=object),
        "sync_time": syncs[sync].astype(np.int64),
        "resent": resent,
        "record_id": text["record_id"][row],
        "category": category[row],
        "type": kind[row],
        "value": value[row],
        "unit": unit[row],
        "start": np.rint(start[row] * 1000).astype(np.int64),
        "end": np.rint(end[row] * 1000).astype(np.int64),
        "offset_min": offset[row],
        "activity": activity[row],
        "source_platform": np.asarray([PLATFORMS[p] for p in text["platform"]], dtype=object)[row],
        "source_id": source[row],
        "source_name": text["source_name"][row],
        "source_device_id": model[row],
        "collector_id": np.full(row.size, collector, dtype=object),
    }
    arrays = []
    for field in READING_SCHEMA:
        values = columns[field.name]
        if pa.types.is_dictionary(field.type):
            arrays.append(pa.array(values, type=pa.string()).dictionary_encode())
        else:
            arrays.append(pa.array(values).cast(field.type))
    return pa.Table.from_arrays(arrays, schema=READING_SCHEMA), skipped
