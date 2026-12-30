-- Every Kafka message passes through this table to the views that read it. It stores nothing itself.
CREATE TABLE IF NOT EXISTS analytics.telemetry_messages
(
    schema_version UInt16,
    delivery_id UUID,
    observation_id UUID,
    point_id UUID,
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    event_time_ns Int64,
    storage_time_ns Int64,
    interval_start_ns Nullable(Int64),
    interval_end_ns Nullable(Int64),
    time_precision LowCardinality(String),
    measurement LowCardinality(String),
    tags Map(String, String),
    integer_fields Map(String, Int64),
    unsigned_fields Map(String, UInt64),
    float_fields Map(String, Float64),
    boolean_fields Map(String, Bool),
    string_fields Map(String, String),
    provider LowCardinality(Nullable(String)),
    native_writer_id Nullable(String),
    collector_id Nullable(String),
    measuring_device_id Nullable(String),
    mapping_version Nullable(String),
    receipt_id Nullable(UUID),
    -- Raw SHA-256 bytes; the Kafka message carries hex and the landing view converts it.
    output_sha256 Nullable(FixedString(32)),
    source_generation String,
    source_partition UInt32,
    source_offset UInt64,
    source_row UInt32,
    source_row_count UInt32,
    typed_partition UInt32,
    typed_offset UInt64,
    landed_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC'),
    CONSTRAINT current_schema CHECK schema_version = 1,
    CONSTRAINT valid_lineage CHECK source_row < source_row_count
)
ENGINE = Null;

-- Tags that the FHIR mapping sets per type. The others describe a single reading.
CREATE OR REPLACE FUNCTION is_code_tag AS k -> match(k, '^(code|category|metaProfile|resourceType|valueCode|valueSystem)');

-- Fills the readings with every message.
CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.readings_feed
TO analytics.readings AS
SELECT
    patient_id, measurement,
    fromUnixTimestamp64Micro(intDiv(storage_time_ns, 1000), 'UTC') AS started_at,
    fromUnixTimestamp64Micro(intDiv(ifNull(interval_end_ns, storage_time_ns), 1000), 'UTC') AS ended_at,
    if(mapContains(numbers, 'value'), numbers['value'], nan) AS value,
    tags['valueUnit'] AS unit,
    if(mapContains(numbers, 'input_value'), numbers['input_value'], nan) AS input_value,
    string_fields['input_unit'] AS input_unit,
    if(match(tags['source-key'], '^[0-9a-f]{64}$'), unhex(tags['source-key']), '') AS source_key,
    string_fields['source_platform'] AS source_platform,
    string_fields['source_id'] AS source_id,
    string_fields['source_name'] AS source_name,
    string_fields['source_device_id'] AS source_device_id,
    ifNull(e.collector_id, '') AS collector_id,
    string_fields['source_record_id'] AS source_record_id,
    observation_id AS record_id,
    if(match(utc_offset, '^[+-][0-9]{2}:[0-9]{2}$'), if(startsWith(utc_offset, '-'), -1, 1) * (
        toInt16(substring(utc_offset, 2, 2)) * 60 + toInt16(substring(utc_offset, 5, 2))), NULL) AS utc_offset_minutes,
    string_fields['timestamp_policy'] AS timestamp_policy,
    tags['version'] AS mapping_version,
    mapConcat(
        mapApply((k, v) -> (k, toJSONString(v)), mapFilter((k, v) -> NOT is_code_tag(k) AND k NOT IN (
            'device-id', 'device-id-reference', 'source-device-id', 'source-key', 'ingestion-source', 'valueUnit',
            'version'), tags)),
        mapApply((k, v) -> (k, toJSONString(v)), mapFilter((k, v) -> NOT startsWith(k, 'ingestion_') AND k NOT IN (
            'input_unit', 'source_platform', 'source_id', 'source_name', 'source_device_id', 'collector_id',
            'source_record_id', 'local_utc_offset', 'timestamp_policy', 'period_start', 'period_end'),
            string_fields)),
        mapApply((k, v) -> (k, toJSONString(v)), mapFilter((k, v) -> k NOT IN ('value', 'input_value'), integer_fields)),
        mapApply((k, v) -> (k, toJSONString(v)), mapFilter((k, v) -> k NOT IN ('value', 'input_value'), unsigned_fields)),
        mapApply((k, v) -> (k, toJSONString(v)), mapFilter((k, v) -> k NOT IN ('value', 'input_value'), float_fields)),
        mapApply((k, v) -> (k, toJSONString(v)), boolean_fields)
    ) AS attributes,
    -- The latest copy is kept, but one that names its device before one that does not.
    typed_offset + if(source_device_id = '', 0, bitShiftLeft(toUInt64(1), 63)) AS version
FROM (
    SELECT *, string_fields['local_utc_offset'] AS utc_offset, mapConcat(float_fields,
        mapApply((k, v) -> (k, toFloat64(v)), integer_fields),
        mapApply((k, v) -> (k, toFloat64(v)), unsigned_fields)) AS numbers
    FROM analytics.telemetry_messages
) AS e;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.measurement_types_feed
TO analytics.measurement_types AS
SELECT
    measurement, tags['version'] AS mapping_version, ifNull(interval_end_ns > storage_time_ns, false) AS lasting,
    argMax(mapFilter((k, v) -> is_code_tag(k), tags), typed_offset) AS codes,
    max(typed_offset) AS version
FROM analytics.telemetry_messages
GROUP BY measurement, mapping_version, lasting;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_kafka_messages
TO analytics.telemetry_messages
AS SELECT
    * REPLACE (unhex(output_sha256) AS output_sha256),
    _partition AS typed_partition,
    _offset AS typed_offset
FROM analytics.telemetry_kafka AS k
-- Qualified, because the REPLACE above shadows the hex column.
WHERE _error = '' AND k.schema_version = 1 AND k.source_row < k.source_row_count
    AND k.patient_id != toUUID('00000000-0000-0000-0000-000000000000')
    AND k.delivery_id != toUUID('00000000-0000-0000-0000-000000000000')
    AND (k.output_sha256 IS NULL OR match(k.output_sha256, '^[0-9a-f]{64}$'));
