"""SQL that lets ClickHouse write whole export files."""

from typing import Literal

type ExportFormat = Literal["csv", "parquet"]

SOURCE_KEY = "if(point_tags['source-key'] = '', 'legacy', point_tags['source-key'])"
# storage_time_ns floored to microseconds, the precision of the exported timestamps.
MICROSECOND = "intDiv(storage_time_ns, 1000) - (storage_time_ns % 1000 < 0)"
# Identifies a reading however often it was sent: by its record ID in the source, else by its content.
READING_KEY = (
    f"if(fields['source_record_id'] NOT IN ('', '\"\"', 'null') AND {SOURCE_KEY} != 'legacy', "
    f"sipHash128({SOURCE_KEY}, fields['source_record_id'], fields['value'], point_tags['valueUnit'], "
    "fields['period_start'], fields['period_end']), "
    f"sipHash128({SOURCE_KEY}, mapSort(mapFilter((k, v) -> k != 't_ingested', fields))))"
)
VALUE_TEXT = "if(startsWith(fields['value'], '\"'), JSONExtractString(fields['value']), fields['value'])"
# Per format: timestamp, value, the field left out of the `fields` column, and the ClickHouse format.
# Parquet keeps numbers as numbers, so a value that is not a number stays in `fields`.
FORMATS = {
    "csv": (
        "formatDateTime(fromUnixTimestamp64Micro(time_us, 'UTC'), '%Y-%m-%dT%H:%i:%S.%fZ')",
        f"if(fields['value'] = 'null', '', {VALUE_TEXT})",
        "k = 'value'",
        "CSVWithNames",
    ),
    "parquet": (
        "fromUnixTimestamp64Micro(time_us, 'UTC')",
        "if(isNaN(value), NULL, value)",
        "k = 'value' AND NOT isNaN(value)",
        "Parquet",
    ),
}
# The import service's own IDs and checksums, which make up half of a file. The JSON endpoints return them.
INTERNAL_FIELD = "k = 't_ingested' OR startsWith(k, 'ingestion_')"
# The fields that have no column of their own, as JSON. Their values are JSON texts already.
FIELDS_TEXT = (
    "if(empty(extra), '', concat('{', arrayStringConcat(arrayMap((k, v) -> "
    "concat(toJSONString(k), ':', v), mapKeys(extra), mapValues(extra)), ','), '}'))"
)
TIME = "patient, measurement, time_us"
POINT = f"{TIME}, storage_time_ns, point_id"
# With more threads, dashboards that load during an export get much slower, and the export needs more memory.
MAX_THREADS = 2


def export_settings(memory_bytes: int) -> dict[str, str]:
    return {
        # Finish the file on ClickHouse's disk first: a failed query is then a clean HTTP error and a slow
        # download does not keep the query running.
        "wait_end_of_query": "1",
        # Stop when db_lord closes the connection. ClickHouse does this only for read-only queries; 2 still allows
        # the settings here.
        "cancel_http_readonly_queries_on_client_close": "1",
        "readonly": "2",
        "max_memory_usage": str(memory_bytes),
        "max_threads": str(MAX_THREADS),
        # Sort on disk, so that the memory hardly depends on the size of the export. Every thread collects this much
        # before it writes to disk. A ratio above 0 would make ClickHouse wait until that share of all memory is used.
        "max_bytes_before_external_sort": str(memory_bytes // (3 * MAX_THREADS)),
        "max_bytes_ratio_before_external_sort": "0",
        # Reading in the order of the table would open all its parts at once, which takes more memory than allowed.
        "optimize_read_in_order": "0",
        # All sorted files are read at the same time, so read them in small pieces.
        "max_block_size": "1024",
        "prefer_external_sort_block_bytes": "1000000",
        "temporary_files_buffer_size": "65536",
        # Parquet holds whole row groups in memory, several at a time.
        "output_format_parquet_row_group_size": "50000",
    }


def export_sql(file_format: ExportFormat, conditions: list[str]) -> str:
    timestamp, value, left_out, output = FORMATS[file_format]
    readings = (
        f"SELECT patient_id AS patient, measurement, {MICROSECOND} AS time_us, storage_time_ns, point_id, "
        f"typed_offset, point_tags['category'] AS category, {value} AS export_value, "
        f"mapSort(mapFilter((k, v) -> NOT ({INTERNAL_FIELD} OR {left_out}), fields)) AS extra, "
        f"{FIELDS_TEXT} AS fields_text, {READING_KEY} AS reading_key "
        f"FROM analytics.telemetry_points WHERE {' AND '.join(conditions)}"
    )
    # Only this step sorts all rows; the next two only reorder the readings of one time.
    # It keeps the last write of each point, like the view deduplicated_points. Unlike FINAL it can sort on disk,
    # and it does not open all parts of the table at once.
    points = f"SELECT * FROM ({readings}) ORDER BY {POINT}, typed_offset DESC LIMIT 1 BY {POINT}"
    # Copies of a reading have the same time. The first one stays.
    unique = (
        f"SELECT * FROM ({points}) ORDER BY {TIME}, reading_key, storage_time_ns, point_id "
        f"LIMIT 1 BY {TIME}, reading_key"
    )
    return (
        f"SELECT {timestamp} AS timestamp, measurement, toString(patient) AS patient_id, category, "
        f"export_value AS value, fields_text AS fields FROM ({unique}) ORDER BY {POINT} FORMAT {output}"
    )
