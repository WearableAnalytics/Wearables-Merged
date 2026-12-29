"""Readings as ``wearables-numeric/1`` upload requests, grouped the way the mobile app groups them.

Mirrors ``prepareHealthUploads`` in ``mobile_app/lib/services/health_upload.dart``: one request holds one
source, up to ``max_readings`` readings and ``max_body_bytes`` bytes.
"""

from collections.abc import Iterator
from itertools import pairwise
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import numpy as np
import orjson
import pyarrow as pa

from .readings import CUMULATIVE, INSTANTANEOUS, UploadPolicy, millis

CONTRACT = "wearables-numeric/1"


def _iso(times: np.ndarray) -> list[str]:
    return [f"{stamp}Z" for stamp in np.datetime_as_string(times.astype("datetime64[ms]"))]


def _offset(minutes: int) -> str:
    hours, rest = divmod(abs(minutes), 60)
    return f"{'-' if minutes < 0 else '+'}{hours:02d}:{rest:02d}"


def _encode(readings: pa.Table) -> tuple[list[orjson.Fragment], list[str], list[str]]:
    """Encode every reading once; records that several syncs send share the encoded bytes."""
    starts, ends = millis(readings["start"]), millis(readings["end"])
    start_text, end_text = _iso(starts), _iso(ends)
    seconds = ((ends - starts) // 1000).tolist()  # whole seconds, like the app
    text = {name: readings[name].to_pylist() for name in ("type", "unit", "category", "activity", "source_device_id")}
    values, offsets = readings["value"].to_pylist(), readings["offset_min"].to_pylist()
    done: dict[str, orjson.Fragment] = {}
    encoded = []
    for k, record_id in enumerate(readings["record_id"].to_pylist()):
        if (fragment := done.get(record_id)) is None:
            reading = {"type": text["type"][k], "value": values[k], "unit": text["unit"][k]}
            start, end, category = start_text[k], end_text[k], text["category"][k]
            if category == INSTANTANEOUS:
                reading["timestamp"] = start
            elif category == CUMULATIVE:
                reading |= {"periodStart": start, "periodEnd": end, "duration": seconds[k]}
            else:
                reading |= {"startTime": start, "endTime": end, "durationMinutes": values[k]}
            if (activity := text["activity"][k]) is not None:
                reading["workoutActivityType"] = activity.upper()
            reading["localUtcOffset"] = _offset(offsets[k])
            reading["sourceRecordId"] = record_id
            if (device := text["source_device_id"][k]) is not None:
                reading["sourceDeviceId"] = device
            fragment = done[record_id] = orjson.Fragment(orjson.dumps(reading))
        encoded.append(fragment)
    return encoded, start_text, end_text


def upload_bodies(readings: pa.Table, policy: UploadPolicy) -> Iterator[dict[str, Any]]:
    """Yield the upload requests of one persona in sending order. ``readings`` comes from ``persona_readings``."""
    if not readings.num_rows:
        return
    sync = millis(readings["sync_time"])
    source = readings["source_id"].combine_chunks().indices.to_numpy()
    encoded, starts, ends = _encode(readings)
    categories = readings["category"].to_pylist()
    breaks = np.flatnonzero((np.diff(sync) != 0) | (np.diff(source) != 0)) + 1
    edges = [0, *breaks.tolist(), len(encoded)]
    sequence = 0
    sync_times = np.unique(sync)
    previous = dict(zip(sync_times[1:].tolist(), _iso(sync_times[:-1]), strict=True))
    for low, high in pairwise(edges):
        head = readings.slice(low, 1).to_pylist()[0]
        at = int(sync[low])
        pending = [(k, min(k + policy.max_readings, high)) for k in range(low, high, policy.max_readings)]
        while pending:
            a, b = pending.pop(0)
            key = str(uuid5(NAMESPACE_URL, f"persona-gen/{head['patient_id']}/{sequence}"))
            measurements: dict[str, list[Any]] = {"instantaneous": [], "cumulative": [], "duration": []}
            for category, reading in zip(categories[a:b], encoded[a:b], strict=True):
                measurements[category].append(reading)
            sent_at = _iso(sync[low : low + 1])[0]
            body = orjson.dumps(
                {
                    "deviceInfo": {
                        "platform": "iOS" if head["source_platform"] == "apple-health" else "Android",
                        "deviceId": head["collector_id"],
                    },
                    "batchInfo": {
                        "batchId": key,
                        "collectionStart": min(starts[a:b]),
                        "collectionEnd": max(sent_at, *ends[a:b]),
                        "lastSendTime": previous.get(at),
                        "dataPointCount": b - a,
                    },
                    "measurements": measurements,
                    "sourceName": head["source_name"],
                    "sourcePlatform": head["source_platform"],
                    "sourceId": head["source_id"],
                    "contractVersion": CONTRACT,
                    "totalStepsToday": None,
                    "timestamp": sent_at,
                }
            )
            if len(body) > policy.max_body_bytes:
                if b - a == 1:
                    raise ValueError("One reading does not fit into max_body_bytes")
                middle = (a + b) // 2
                pending[:0] = [(a, middle), (middle, b)]
                continue
            yield {
                "patient_id": head["patient_id"],
                "sync_time": at // 1000,
                "sequence": sequence,
                "upload_key": key,
                "readings": b - a,
                "body": body,
            }
            sequence += 1
