"""How the typed readings become the tags and fields that clients receive."""

READINGS = "analytics.readings"
TYPES = "analytics.measurement_types"
OVERVIEW = "analytics.patient_measurements"
# Each partition can be deduplicated by itself, because the start of a reading is part of its key.
FINAL_SETTINGS = {"do_not_merge_across_partitions_select_final": 1}
SOURCE_KEY_TEXT = "if(source_key = toFixedString('', 32), '', lower(hex(source_key)))"
SOURCE_KEY = f"if(source_key = toFixedString('', 32), 'legacy', {SOURCE_KEY_TEXT})"
LASTING = "ended_at > started_at"
TYPE = "measurement, mapping_version, lasting"
COLUMNS = (
    "patient_id, measurement, started_at, ended_at, value, unit, input_value, input_unit, source_key, source_platform, "
    "source_id, source_name, source_device_id, collector_id, source_record_id, record_id, utc_offset_minutes, "
    "timestamp_policy, mapping_version, attributes"
)
NEWEST_FIRST = "started_at DESC, measurement, source_key, ended_at, value, unit"
# Tags that differ between readings of one type. All others come from TYPES.
TAG_COLUMNS = {
    "device-id": "toString(patient_id)",
    "device-id-reference": "concat('Patient/', toString(patient_id))",
    "source-device-id": "toString(collector_id)",
    "source-key": SOURCE_KEY_TEXT,
    "valueUnit": "toString(unit)",
    "version": "toString(mapping_version)",
}


def _map(entries: dict[str, str], empty: str) -> str:
    items = ", ".join(f"'{name}', {value}" for name, value in entries.items())
    return f"CAST(mapFilter((k, v) -> v NOT IN {empty}, map({items})), 'Map(LowCardinality(String), String)')"


def _number(name: str) -> str:
    return f"if(isNaN({name}), '', toJSONString({name}))"


def _text(name: str) -> str:
    return f"toJSONString(toString({name}))"


def _time(name: str) -> str:
    # Like the mapper: a fraction of three or six digits, or none.
    digits = f"replaceRegexpOne(formatDateTime({name}, '%Y-%m-%dT%H:%i:%S.%f'), '(\\\\.000000|000)$', '')"
    return f"""if({LASTING}, concat('"', {digits}, 'Z"'), '')"""


OFFSET = "abs(ifNull(utc_offset_minutes, 0))"
TAGS = f"mapConcat(code_tags, {_map(TAG_COLUMNS, "('')")})"
FIELD_COLUMNS = {
    "value": _number("value"),
    "input_value": _number("input_value"),
    "input_unit": _text("input_unit"),
    "source_platform": _text("source_platform"),
    "source_id": _text("source_id"),
    "source_name": _text("source_name"),
    "source_device_id": _text("source_device_id"),
    "collector_id": _text("collector_id"),
    "source_record_id": _text("source_record_id"),
    "timestamp_policy": _text("timestamp_policy"),
    "ingestion_record_id": _text("record_id"),
    "local_utc_offset": (
        f"""if(isNull(utc_offset_minutes), '', concat('"', if(ifNull(utc_offset_minutes, 0) < 0, '-', '+'), """
        f"""leftPad(toString(intDiv({OFFSET}, 60)), 2, '0'), ':', leftPad(toString({OFFSET} % 60), 2, '0'), '"'))"""
    ),
    "period_start": _time("started_at"),
    "period_end": _time("ended_at"),
}


def fields_map(leave_out: tuple[str, ...] = ()) -> str:
    kept = {name: value for name, value in FIELD_COLUMNS.items() if name not in leave_out}
    return f"""mapConcat(attributes, {_map(kept, "('', '\"\"')")})"""


FIELDS = fields_map()


def readings(conditions: list[str], suffix: str = "") -> str:
    return f"SELECT {COLUMNS} FROM {READINGS} FINAL WHERE {' AND '.join(conditions)} {suffix}"


def with_codes(rows: str) -> str:
    """Add the tags of each type to ``rows`` as ``code_tags``."""
    return (
        f"(SELECT r.*, t.codes AS code_tags FROM (SELECT *, {LASTING} AS lasting FROM ({rows})) AS r "
        f"LEFT JOIN (SELECT {TYPE}, codes FROM {TYPES} FINAL) AS t USING ({TYPE}))"
    )


def types_where(condition: str) -> str:
    """Select readings by the tags of their type."""
    return f"(measurement, mapping_version, {LASTING}) IN (SELECT {TYPE} FROM {TYPES} FINAL WHERE {condition})"
