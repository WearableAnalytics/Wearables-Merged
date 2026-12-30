-- One row per reading. The sorting key is the duplicate rule: an exact copy replaces the earlier row, and
-- readings that differ in any of these columns are all kept.
CREATE TABLE IF NOT EXISTS analytics.readings
(
    patient_id UUID,
    measurement LowCardinality(String),
    started_at DateTime64(6, 'UTC') CODEC(Delta, ZSTD),
    -- The same as started_at for a reading of one moment.
    ended_at DateTime64(6, 'UTC') CODEC(Delta, ZSTD),
    value Float64 CODEC(ZSTD),
    unit LowCardinality(String),
    -- As sent, before the unit conversion.
    input_value Float64 CODEC(ZSTD),
    input_unit LowCardinality(String),
    -- SHA-256 that identifies the data source. Zeros: the upload did not name its source app.
    source_key FixedString(32) CODEC(ZSTD),
    source_platform LowCardinality(String),
    source_id LowCardinality(String),
    source_name LowCardinality(String),
    source_device_id LowCardinality(String),
    collector_id LowCardinality(String),
    source_record_id String CODEC(ZSTD),
    -- The accepted record in the import service.
    record_id UUID CODEC(ZSTD),
    -- Local time of the patient at the start. NULL: unknown.
    utc_offset_minutes Nullable(Int16) CODEC(ZSTD),
    timestamp_policy LowCardinality(String),
    mapping_version LowCardinality(String),
    -- Fields without a column of their own, as JSON values.
    attributes Map(LowCardinality(String), String) CODEC(ZSTD),
    -- The copy with the highest version is kept.
    version UInt64 CODEC(Delta, ZSTD)
)
ENGINE = ReplacingMergeTree(version)
PARTITION BY toYear(started_at)
PRIMARY KEY (patient_id, measurement, started_at)
ORDER BY (patient_id, measurement, started_at, source_key, ended_at, value, unit)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- What the FHIR mapping says about a type, once instead of with every reading. Some types have other codes
-- when a reading lasts, and codes can change with the mapping.
CREATE TABLE IF NOT EXISTS analytics.measurement_types
(
    measurement LowCardinality(String),
    mapping_version LowCardinality(String),
    lasting Bool,
    codes Map(LowCardinality(String), String),
    version UInt64
)
ENGINE = ReplacingMergeTree(version)
ORDER BY (measurement, mapping_version, lasting)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- What each patient has, per measurement type: the names that are set, data sources and time range. Kept
-- current by every insert, so listing measurements does not scan the readings. Rows are only merged, never
-- removed: after deleting readings, delete their rows here too.
CREATE TABLE IF NOT EXISTS analytics.patient_measurements
(
    patient_id UUID,
    measurement LowCardinality(String),
    mapping_version LowCardinality(String),
    lasting Bool,
    fields SimpleAggregateFunction(groupUniqArrayArray, Array(String)),
    source_keys SimpleAggregateFunction(groupUniqArrayArray, Array(String)),
    first_at SimpleAggregateFunction(min, DateTime64(6, 'UTC')),
    last_at SimpleAggregateFunction(max, DateTime64(6, 'UTC'))
)
ENGINE = AggregatingMergeTree
ORDER BY (patient_id, measurement, mapping_version, lasting)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.patient_measurements_feed
TO analytics.patient_measurements AS
SELECT
    patient_id, measurement, mapping_version, ended_at > started_at AS lasting,
    groupUniqArrayArray(arrayConcat(
        arrayMap(name -> concat('attributes.', toString(name)), mapKeys(attributes)),
        mapKeys(mapFilter((name, is_set) -> is_set, map(
            'ended_at', ended_at > started_at,
            'value', NOT isNaN(value),
            'unit', unit != '',
            'input_value', NOT isNaN(input_value),
            'input_unit', input_unit != '',
            'source_key', source_key != toFixedString('', 32),
            'source_platform', source_platform != '',
            'source_id', source_id != '',
            'source_name', source_name != '',
            'source_device_id', source_device_id != '',
            'collector_id', collector_id != '',
            'source_record_id', source_record_id != '',
            'record_id', true,
            'utc_offset_minutes', isNotNull(utc_offset_minutes),
            'timestamp_policy', timestamp_policy != '',
            'mapping_version', mapping_version != ''))))) AS fields,
    groupUniqArrayIf(lower(hex(source_key)), source_key != toFixedString('', 32)) AS source_keys,
    min(started_at) AS first_at,
    max(started_at) AS last_at
FROM analytics.readings
GROUP BY patient_id, measurement, mapping_version, lasting;

GRANT SELECT ON analytics.readings TO telemetry_db_lord;
GRANT SELECT ON analytics.measurement_types TO telemetry_db_lord;
GRANT SELECT ON analytics.patient_measurements TO telemetry_db_lord;
