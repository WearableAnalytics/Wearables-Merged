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
# Per format: timestamp, value, the fields left out of the `fields` column, and the ClickHouse format.
# Parquet keeps numbers as numbers, so a value that is not a number stays in `fields`.
FORMATS = {
    "csv": (
        "formatDateTime(fromUnixTimestamp64Micro(time_us, 'UTC'), '%Y-%m-%dT%H:%i:%S.%fZ')",
        f"if(fields['value'] = 'null', '', {VALUE_TEXT})",
        "k IN ('t_ingested', 'value')",
        "CSVWithNames",
    ),
    "parquet": (
        "fromUnixTimestamp64Micro(time_us, 'UTC')",
        "if(isNaN(value), NULL, value)",
        "k = 't_ingested' OR (k = 'value' AND NOT isNaN(value))",
        "Parquet",
    ),
}
# Keeps the last write of each point, as the view deduplicated_points does. Unlike FINAL it can be sorted on disk,
# and it does not open all parts of the table at once.
VERSION = (
    "row_number() OVER (PARTITION BY patient, measurement, time_us, storage_time_ns, point_id "
    "ORDER BY typed_offset DESC)"
)
# Copies of a reading have the same time, so only the readings of one time are compared at once.
EARLIER_COPIES = (
    "groupArray(reading_key) OVER (PARTITION BY patient, measurement, time_us ORDER BY storage_time_ns, point_id "
    "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)"
)
# More threads finish little sooner, but leave more sorted files to merge, which takes memory.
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
        # All sorted files are read at the same time, so read them in small pieces.
        "max_block_size": "1024",
        "prefer_external_sort_block_bytes": "1000000",
        "temporary_files_buffer_size": "65536",
        # Parquet holds whole row groups in memory, several at a time.
        "output_format_parquet_row_group_size": "100000",
    }


def export_sql(file_format: ExportFormat, conditions: list[str]) -> str:
    timestamp, value, left_out, output = FORMATS[file_format]
    return (
        f"SELECT {timestamp} AS timestamp, measurement, toString(patient) AS patient_id, category, "
        "export_value AS value, if(empty(extra), '', concat('{', arrayStringConcat(arrayMap((k, v) -> "
        "concat(toJSONString(k), ':', v), mapKeys(extra), mapValues(extra)), ','), '}')) AS fields FROM ("
        f"SELECT *, {EARLIER_COPIES} AS earlier_copies FROM ("
        f"SELECT *, {VERSION} AS version FROM ("
        f"SELECT {MICROSECOND} AS time_us, measurement, patient_id AS patient, storage_time_ns, point_id, "
        f"point_tags['category'] AS category, {value} AS export_value, "
        f"mapSort(mapFilter((k, v) -> NOT ({left_out}), fields)) AS extra, {READING_KEY} AS reading_key, "
        f"typed_offset FROM analytics.telemetry_points WHERE {' AND '.join(conditions)})) WHERE version = 1) "
        "WHERE NOT has(earlier_copies, reading_key) "
        f"ORDER BY patient, measurement, time_us, storage_time_ns, point_id FORMAT {output}"
    )
