CREATE TABLE IF NOT EXISTS analytics.telemetry_kafka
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
    source_row_count UInt32
)
ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'kafka:9092',
    kafka_topic_list = 'wearables-telemetry-v1',
    kafka_group_name = 'clickhouse-telemetry-v1',
    kafka_format = 'JSONEachRow',
    kafka_handle_error_mode = 'stream',
    kafka_commit_on_select = 0,
    -- The server default, stated explicitly. It bounds receipt confirmation latency;
    -- lower values create more small parts.
    kafka_flush_interval_ms = 7500;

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

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_kafka_rejects
TO analytics.telemetry_sink_rejects
AS SELECT
    _topic AS topic,
    _partition AS partition,
    _offset AS offset,
    if(_error != '', 'invalid JSON or column type', 'unsupported event schema or missing event data') AS reason
FROM analytics.telemetry_kafka
WHERE _error != '' OR schema_version != 1 OR source_row >= source_row_count
    OR delivery_id = toUUID('00000000-0000-0000-0000-000000000000')
    OR NOT (output_sha256 IS NULL OR match(output_sha256, '^[0-9a-f]{64}$'));

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_kafka_landing
TO analytics.telemetry_events
AS SELECT
    * REPLACE (unhex(output_sha256) AS output_sha256),
    _partition AS typed_partition,
    _offset AS typed_offset
FROM analytics.telemetry_kafka AS k
-- Qualified, because the REPLACE above shadows the hex column.
WHERE _error = '' AND k.schema_version = 1 AND k.source_row < k.source_row_count
    AND k.delivery_id != toUUID('00000000-0000-0000-0000-000000000000')
    AND (k.output_sha256 IS NULL OR match(k.output_sha256, '^[0-9a-f]{64}$'));
