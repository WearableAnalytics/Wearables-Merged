"""SQL that lets ClickHouse write whole export files."""

from typing import Literal

from app.db.clickhouse.readings import FINAL_SETTINGS, fields_map, readings, with_codes

type ExportFormat = Literal["csv", "parquet"]

# The import service's own ID, which the JSON endpoints return.
INTERNAL_FIELD = "ingestion_record_id"
# Per format: timestamp, value and the ClickHouse format. Parquet keeps numbers as numbers.
FORMATS = {
    "csv": (
        "formatDateTime(started_at, '%Y-%m-%dT%H:%i:%S.%fZ')",
        "if(isNaN(value), '', toJSONString(value))",
        "CSVWithNames",
    ),
    "parquet": ("started_at", "if(isNaN(value), NULL, value)", "Parquet"),
}
EXTRA = fields_map(("value", INTERNAL_FIELD))
# The fields that have no column of their own, as JSON. Their values are JSON texts already.
FIELDS_TEXT = (
    "if(empty(extra), '', concat('{', arrayStringConcat(arrayMap((k, v) -> "
    "concat(toJSONString(k), ':', v), mapKeys(extra), mapValues(extra)), ','), '}'))"
)
# Few threads, to leave processors for dashboards that load during an export and to need less memory.
MAX_THREADS = 2


def export_settings(memory_bytes: int) -> dict[str, str]:
    return {
        **{name: str(value) for name, value in FINAL_SETTINGS.items()},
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
    timestamp, value, output = FORMATS[file_format]
    rows = (
        f"SELECT *, {value} AS export_value, code_tags['category'] AS category, mapSort({EXTRA}) AS extra "
        f"FROM {with_codes(readings(conditions))}"
    )
    return (
        f"SELECT {timestamp} AS timestamp, measurement, toString(patient) AS patient_id, category, "
        f"export_value AS value, {FIELDS_TEXT} AS fields "
        f"FROM (SELECT * EXCEPT (patient_id, value), patient_id AS patient, value AS number FROM ({rows})) "
        f"ORDER BY patient, measurement, started_at, source_key, ended_at, number, unit FORMAT {output}"
    )
