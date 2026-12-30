CREATE DATABASE IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS analytics.telemetry_events
(
    schema_version UInt16,
    delivery_id UUID,
    observation_id UUID,
    point_id UUID,
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    event_time_ns Int64 CODEC(DoubleDelta, ZSTD),
    storage_time_ns Int64 CODEC(DoubleDelta, ZSTD),
    event_at DateTime64(9, 'UTC') MATERIALIZED fromUnixTimestamp64Nano(event_time_ns, 'UTC'),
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
    source_offset UInt64 CODEC(Delta, ZSTD),
    source_row UInt32,
    source_row_count UInt32,
    typed_partition UInt32,
    typed_offset UInt64 CODEC(Delta, ZSTD),
    landed_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC') CODEC(DoubleDelta, ZSTD),
    CONSTRAINT current_schema CHECK schema_version = 1,
    CONSTRAINT valid_lineage CHECK source_row < source_row_count
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(event_at)
PRIMARY KEY (scope_id, dataset_id, patient_id, event_at)
ORDER BY (scope_id, dataset_id, patient_id, event_at, delivery_id)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- Diagnostic view for duplicate deliveries kept in the landing table.
CREATE OR REPLACE VIEW analytics.telemetry_deliveries AS
SELECT *, event_at
FROM analytics.telemetry_events
ORDER BY typed_partition, typed_offset
LIMIT 1 BY scope_id, dataset_id, delivery_id;

-- Keep lookup rows for 30 days, beyond the default 7-day observation window.
CREATE TABLE IF NOT EXISTS analytics.receipt_index
(
    receipt_id UUID,
    output_sha256 FixedString(32),
    storage_time_ns Int64,
    delivery_id UUID,
    source_row UInt32,
    source_row_count UInt32,
    landed_at DateTime DEFAULT now()
)
ENGINE = MergeTree
ORDER BY receipt_id
TTL landed_at + INTERVAL 30 DAY
SETTINGS index_granularity = 128, fsync_after_insert = 1, fsync_part_directory = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.receipt_index_feed
TO analytics.receipt_index AS
SELECT
    assumeNotNull(receipt_id) AS receipt_id,
    assumeNotNull(output_sha256) AS output_sha256,
    storage_time_ns, delivery_id, source_row, source_row_count
FROM analytics.telemetry_events AS e
-- Qualified, because the aliases above shadow the Nullable columns.
WHERE e.receipt_id IS NOT NULL AND e.output_sha256 IS NOT NULL;

-- Kafka messages that could not be stored, also those of the plugins.
CREATE TABLE IF NOT EXISTS analytics.telemetry_sink_rejects
(
    topic LowCardinality(String),
    partition UInt32,
    offset UInt64,
    reason LowCardinality(String),
    recorded_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC')
)
ENGINE = MergeTree
ORDER BY (topic, partition, offset)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE ROLE IF NOT EXISTS telemetry_receipt;
GRANT SELECT ON analytics.receipt_index TO telemetry_receipt;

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
