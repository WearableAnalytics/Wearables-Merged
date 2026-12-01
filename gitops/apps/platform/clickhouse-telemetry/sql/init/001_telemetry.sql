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
    event_time_ns Int64 CODEC(DoubleDelta, ZSTD),
    storage_time_ns Int64 CODEC(DoubleDelta, ZSTD),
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
    -- Raw SHA-256 bytes; the Kafka message carries hex and the landing view converts it.
    output_sha256 Nullable(FixedString(32)),
    source_generation Nullable(String),
    source_partition Nullable(UInt32),
    source_offset Nullable(UInt64) CODEC(Delta, ZSTD),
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
PRIMARY KEY (scope_id, dataset_id, subject_key, event_at)
ORDER BY (scope_id, dataset_id, subject_key, event_at, delivery_id)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE TABLE IF NOT EXISTS analytics.telemetry_identity_repairs
(
    scope_id UUID,
    dataset_id UUID,
    delivery_id UUID,
    receipt_id UUID,
    subject_key UUID,
    case_key UUID,
    repaired_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC')
)
ENGINE = ReplacingMergeTree
ORDER BY (scope_id, dataset_id, delivery_id, receipt_id, subject_key, case_key)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- A repair applies only while every repair row of a delivery names the same identity.
CREATE OR REPLACE VIEW analytics.telemetry_applied_repairs AS
SELECT scope_id, dataset_id, delivery_id, receipt_id,
    any(r.subject_key) AS subject_key, any(r.case_key) AS case_key
FROM analytics.telemetry_identity_repairs AS r
GROUP BY scope_id, dataset_id, delivery_id, receipt_id
HAVING uniqExact(r.subject_key, r.case_key) = 1;

CREATE OR REPLACE VIEW analytics.telemetry_conflicting_repairs AS
SELECT scope_id, dataset_id, delivery_id
FROM analytics.telemetry_identity_repairs
GROUP BY scope_id, dataset_id, delivery_id, receipt_id
HAVING uniqExact(subject_key, case_key) > 1;

-- Diagnostic views over the landing table. They deduplicate the whole table at query
-- time, so readers use analytics.telemetry_points instead.
CREATE OR REPLACE VIEW analytics.telemetry_source_deliveries AS
SELECT *, event_at
FROM analytics.telemetry_events
ORDER BY typed_partition, typed_offset
LIMIT 1 BY scope_id, dataset_id, delivery_id;

CREATE OR REPLACE VIEW analytics.telemetry_deliveries AS
SELECT d.* REPLACE (
    if(repair.applied AND d.identity_quality = 'unresolved', repair.subject_key, d.subject_key) AS subject_key,
    if(repair.applied AND d.identity_quality = 'unresolved', repair.case_key, d.case_key) AS case_key,
    if(repair.applied AND d.identity_quality = 'unresolved', 'resolved', d.identity_quality) AS identity_quality
)
FROM analytics.telemetry_source_deliveries AS d
LEFT JOIN (
    SELECT *, true AS applied FROM analytics.telemetry_applied_repairs
) AS repair
ON d.scope_id = repair.scope_id AND d.dataset_id = repair.dataset_id
    AND d.delivery_id = repair.delivery_id AND d.receipt_id = repair.receipt_id;

-- Unresolved events carry the nil subject (importservice telemetry_events.UNRESOLVED),
-- so this reads only the unresolved range of the landing table's primary key.
CREATE OR REPLACE VIEW analytics.telemetry_unresolved_receipts
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT scope_id, dataset_id, delivery_id, assumeNotNull(receipt_id) AS receipt_id,
    lower(hex(output_sha256)) AS output_sha256, storage_time_ns,
    tags['device-id-reference'] AS patient_reference, tags['device-id'] AS patient_selector
FROM analytics.telemetry_events AS e
WHERE e.subject_key = toUUID('00000000-0000-0000-0000-000000000000')
    AND e.identity_quality = 'unresolved' AND e.receipt_id IS NOT NULL
    AND (e.scope_id, e.dataset_id, e.delivery_id, assumeNotNull(e.receipt_id)) NOT IN (
        SELECT scope_id, dataset_id, delivery_id, receipt_id FROM analytics.telemetry_applied_repairs
    )
ORDER BY typed_partition, typed_offset
LIMIT 1 BY scope_id, dataset_id, delivery_id;

CREATE ROLE IF NOT EXISTS telemetry_identity_repair;
GRANT SELECT ON analytics.telemetry_unresolved_receipts TO telemetry_identity_repair;
GRANT INSERT ON analytics.telemetry_identity_repairs TO telemetry_identity_repair;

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

CREATE OR REPLACE VIEW analytics.receipt_deliveries
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT DISTINCT receipt_id, lower(hex(output_sha256)) AS output_sha256, storage_time_ns,
    source_row, source_row_count, delivery_id
FROM analytics.receipt_index;

CREATE ROLE IF NOT EXISTS telemetry_receipt;
GRANT SELECT ON analytics.receipt_deliveries TO telemetry_receipt;
GRANT SELECT ON analytics.receipt_index TO telemetry_receipt;
