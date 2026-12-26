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
# Follows the table's sorting key, so ClickHouse merges sorted parts instead of sorting everything in memory.
TABLE_ORDER = "ORDER BY patient, measurement, storage_time_ns, point_id"
SETTINGS = {
    # Finish the file on ClickHouse's disk first: a failed query is then a clean HTTP error and a slow
    # download does not keep the query running.
    "wait_end_of_query": "1",
    # Exports share the memory limit of db_lord's ClickHouse user with all other reads.
    "max_memory_usage": "2500000000",
    "max_threads": "4",
    "max_block_size": "8192",
}


def export_sql(file_format: ExportFormat, conditions: list[str]) -> str:
    timestamp, value, left_out, output = FORMATS[file_format]
    return (
        f"SELECT {timestamp} AS timestamp, measurement, toString(patient) AS patient_id, category, "
        "export_value AS value, if(empty(extra), '', concat('{', arrayStringConcat(arrayMap((k, v) -> "
        "concat(toJSONString(k), ':', v), mapKeys(extra), mapValues(extra)), ','), '}')) AS fields FROM ("
        f"SELECT {MICROSECOND} AS time_us, measurement, patient_id AS patient, storage_time_ns, point_id, "
        f"point_tags['category'] AS category, {value} AS export_value, "
        f"mapSort(mapFilter((k, v) -> NOT ({left_out}), fields)) AS extra, {READING_KEY} AS reading_key "
        f"FROM analytics.deduplicated_points WHERE {' AND '.join(conditions)}) "
        f"{TABLE_ORDER} LIMIT 1 BY patient, measurement, time_us, reading_key FORMAT {output}"
    )
