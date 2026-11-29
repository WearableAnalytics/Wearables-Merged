CREATE DATABASE IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS analytics.telemetry_events
(
    schema_version UInt16,
    delivery_id UUID,
    observation_id UUID,
    point_id UUID,
    scope_id UUID,
    dataset_id UUID,
    subject_key UUID,
    case_key Nullable(UUID),
    event_time_ns Int64,
    storage_time_ns Int64,
    event_at DateTime64(9, 'UTC') MATERIALIZED fromUnixTimestamp64Nano(event_time_ns, 'UTC'),
    interval_start_ns Nullable(Int64),
    interval_end_ns Nullable(Int64),
    source_offset_minutes Nullable(Int16),
    source_timezone Nullable(String),
    time_precision LowCardinality(String),
    identity_quality LowCardinality(String),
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
    output_sha256 Nullable(FixedString(64)),
    source_generation Nullable(String),
    source_partition Nullable(UInt32),
    source_offset Nullable(UInt64),
    source_row UInt32,
    source_row_count UInt32,
    typed_partition UInt32,
    typed_offset UInt64,
    landed_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC'),
    CONSTRAINT current_schema CHECK schema_version = 1,
    CONSTRAINT valid_lineage CHECK source_row < source_row_count
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(event_at)
PRIMARY KEY (scope_id, dataset_id, subject_key, event_at)
ORDER BY (scope_id, dataset_id, subject_key, event_at, delivery_id)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE OR REPLACE VIEW analytics.telemetry_deliveries AS
SELECT *, event_at
FROM analytics.telemetry_events
ORDER BY typed_partition, typed_offset
LIMIT 1 BY scope_id, dataset_id, subject_key, event_at, delivery_id;

CREATE OR REPLACE VIEW analytics.receipt_deliveries
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT receipt_id, output_sha256, storage_time_ns, source_row, source_row_count, delivery_id
FROM analytics.telemetry_deliveries
WHERE receipt_id IS NOT NULL;

CREATE ROLE IF NOT EXISTS telemetry_receipt;
GRANT SELECT ON analytics.receipt_deliveries TO telemetry_receipt;

-- Fine index granularity reduces rows read for receipt ID lookups.
CREATE TABLE IF NOT EXISTS analytics.receipt_index
(
    receipt_id UUID,
    output_sha256 FixedString(64),
    storage_time_ns Int64,
    delivery_id UUID,
    source_row UInt32,
    source_row_count UInt32
)
ENGINE = MergeTree
ORDER BY receipt_id
SETTINGS index_granularity = 128, fsync_after_insert = 1, fsync_part_directory = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.receipt_index_feed
TO analytics.receipt_index AS
SELECT
    assumeNotNull(receipt_id) AS receipt_id,
    assumeNotNull(output_sha256) AS output_sha256,
    storage_time_ns, delivery_id, source_row, source_row_count
FROM analytics.telemetry_events
WHERE receipt_id IS NOT NULL AND output_sha256 IS NOT NULL;

CREATE ROLE IF NOT EXISTS telemetry_receipt;
GRANT SELECT ON analytics.receipt_index TO telemetry_receipt;
