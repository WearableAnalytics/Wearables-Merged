"""Translate mapper line protocol into the wearable telemetry v1 contract."""

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from .projection import split_escaped

NAMESPACE = UUID("576cc95f-960f-4fb2-afda-1f585eb999a5")
MIN_TIME_NS = -2208988800000000000  # DateTime64 starts in 1900.
MAX_TIME_NS = 2**63 - 1
INTEGER = re.compile(r"[+-]?\d+[iu]")
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
HASH = re.compile(r"[0-9a-f]{64}")
RFC3339 = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Point:
    measurement: str
    tags: dict
    fields: dict
    timestamp_ns: int


def fields_and_time(value):
    parts = []
    start = 0
    quoted = escaped = False
    for index, char in enumerate(value):
        if not escaped:
            if char == '"':
                quoted = not quoted
            elif not quoted:
                if char == " ":
                    return [*parts, value[start:index]], value[index + 1 :]
                if char == ",":
                    parts.append(value[start:index])
                    start = index + 1
        escaped = char == "\\" and not escaped
    raise ValueError("missing or invalid point timestamp")


def unescape(value, escaped_chars):
    return re.sub(r"\\(.)", lambda match: match[1] if match[1] in escaped_chars else match[0], value)


def split_pair(pair, *, allow_empty=False):
    parts = split_escaped(pair, "=")
    if len(parts) != 2 or not parts[0] or (not parts[1] and not allow_empty):
        raise ValueError("invalid point key/value pair")
    return parts


def field_value(value):
    if value.startswith('"') and value.endswith('"'):
        return "string_fields", unescape(value[1:-1], '\\"')
    if INTEGER.fullmatch(value):
        number = int(value[:-1])
        if value.endswith("u") and 0 <= number < 2**64:
            return "unsigned_fields", number
        if value.endswith("i") and -(2**63) <= number < 2**63:
            return "integer_fields", number
        raise ValueError("field integer out of range")
    if value.lower() in {"t", "true", "f", "false"}:
        return "boolean_fields", value.lower() in {"t", "true"}
    if NUMBER.fullmatch(value) and math.isfinite(number := float(value)):
        return "float_fields", number
    raise ValueError("unsupported point field value")


def parse_point(line):
    if not line or len(line.encode()) > 64_000 or "\x00" in line or "\r" in line:
        raise ValueError("invalid point length or characters")
    head, *tail = split_escaped(line, " ")
    parts, timestamp = fields_and_time(" ".join(tail))
    if not re.fullmatch(r"-?\d{1,19}", timestamp):
        raise ValueError("invalid timestamp")
    timestamp_ns = int(timestamp)
    if not MIN_TIME_NS <= timestamp_ns <= MAX_TIME_NS:
        raise ValueError("timestamp outside analytical range")
    measurement, *tags_raw = split_escaped(head, ",")
    if not measurement:
        raise ValueError("missing measurement")
    tags = {}
    for tag in tags_raw:
        key, value = (unescape(part, " ,=\\") for part in split_pair(tag))
        if key in tags:
            raise ValueError("duplicate point tag")
        tags[key] = value
    reference = tags.get("device-id-reference", "")
    if reference.startswith("Patient/") and len(reference) > len("Patient/"):
        tags.setdefault("device-id", reference.removeprefix("Patient/"))
    fields = {}
    for part in parts:
        match = re.fullmatch(r"((?:\\.|[^=\\])+)=([\s\S]+)", part)
        if not match:
            raise ValueError("invalid field key")
        key, value = match.groups()
        key = unescape(key, " ,=\\")
        if key in fields:
            raise ValueError("duplicate point field")
        fields[key] = field_value(value)
    return Point(unescape(measurement, " ,\\"), tags, fields, timestamp_ns)


def interval_bound(value):
    match = RFC3339.fullmatch(value or "")
    if match is None:
        return None
    whole, fraction, offset = match.groups()
    try:
        delta = datetime.fromisoformat(whole + offset) - EPOCH
    except ValueError:
        return None
    bound = (delta.days * 86400 + delta.seconds) * 10**9 + int((fraction or "").ljust(9, "0"))
    return bound if MIN_TIME_NS <= bound <= MAX_TIME_NS else None


def stable_id(*values):
    return str(uuid5(NAMESPACE, json.dumps(values, sort_keys=True, separators=(",", ":"))))


def make_event(point, *, scope, dataset, coordinate, row, row_count, kafka_key):
    reference = point.tags.get("device-id-reference", "")
    try:
        patient = UUID(reference.removeprefix("Patient/"))
    except ValueError:
        raise ValueError("missing or invalid patient reference") from None
    if not patient.int or reference != f"Patient/{patient}" or point.tags.get("device-id") != str(patient):
        raise ValueError("invalid or conflicting patient tags")
    typed_fields = {
        name: {}
        for name in (
            "integer_fields",
            "unsigned_fields",
            "float_fields",
            "boolean_fields",
            "string_fields",
        )
    }
    for field, (kind, value) in point.fields.items():
        typed_fields[kind][field] = value
    strings = typed_fields["string_fields"]
    receipt = strings.get("ingestion_record_id")
    output_hash = strings.get("ingestion_output_sha256")
    if receipt is not None or output_hash is not None:
        # The receipt outbox keys each accepted projection by its journal UUID.
        if not receipt or not HASH.fullmatch(output_hash or "") or kafka_key != receipt.encode():
            raise ValueError("invalid receipt lineage")
        receipt = str(UUID(receipt))
        if row_count != 1:
            raise ValueError("a receipt projection must contain one point")
    source_generation, partition, offset = coordinate
    native_record = strings.get("source_record_id")
    source = point.tags.get("source-key") or strings.get("source_id")
    point_id = stable_id(str(dataset), point.measurement, point.tags, point.timestamp_ns)
    delivery_id = stable_id(receipt, output_hash, row) if receipt else stable_id(*coordinate, row)
    observation_id = receipt or (
        stable_id(str(dataset), source, native_record, point.measurement) if source and native_record else delivery_id
    )
    interval_start = interval_bound(strings.get("period_start"))
    interval_end = interval_bound(strings.get("period_end"))
    complete_interval = interval_start is not None and interval_end is not None and interval_start < interval_end
    return {
        "schema_version": 1,
        "delivery_id": delivery_id,
        "observation_id": observation_id,
        "point_id": point_id,
        "scope_id": str(scope),
        "dataset_id": str(dataset),
        "patient_id": str(patient),
        "event_time_ns": interval_end if complete_interval else point.timestamp_ns,
        "storage_time_ns": point.timestamp_ns,
        "interval_start_ns": interval_start if complete_interval else None,
        "interval_end_ns": interval_end if complete_interval else None,
        "time_precision": "ns",
        "measurement": point.measurement,
        "tags": point.tags,
        **typed_fields,
        "provider": strings.get("source_platform"),
        "native_writer_id": source,
        "collector_id": strings.get("collector_id") or point.tags.get("source-device-id"),
        "measuring_device_id": strings.get("source_device_id"),
        "mapping_version": strings.get("ingestion_mapper_version") or point.tags.get("version"),
        "receipt_id": receipt,
        "output_sha256": output_hash,
        "source_generation": source_generation,
        "source_partition": partition,
        "source_offset": offset,
        "source_row": row,
        "source_row_count": row_count,
    }
