-- Results that plugins publish to wearables-derived-v1. Message format: derived-message.md.

-- One row per result. A later computation of the same result replaces the earlier one,
-- so plugin_version is not part of the key: a plugin update does not duplicate results.
CREATE TABLE IF NOT EXISTS analytics.derived_metrics
(
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    plugin LowCardinality(String),
    kind LowCardinality(String),
    analysis_id LowCardinality(String),
    metric LowCardinality(String),
    label String,
    window_start_ns Int64 CODEC(DoubleDelta, ZSTD),
    window_end_ns Int64 CODEC(DoubleDelta, ZSTD),
    computed_at_ns Int64 CODEC(DoubleDelta, ZSTD),
    plugin_version LowCardinality(String),
    value Nullable(Float64) CODEC(ZSTD),
    unit LowCardinality(String),
    attributes Map(LowCardinality(String), String) CODEC(ZSTD),
    landed_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC') CODEC(DoubleDelta, ZSTD)
)
ENGINE = ReplacingMergeTree(computed_at_ns)
PARTITION BY toYYYYMM(fromUnixTimestamp64Nano(window_end_ns, 'UTC'))
ORDER BY (scope_id, dataset_id, patient_id, plugin, kind, analysis_id, metric, label, window_start_ns, window_end_ns)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE TABLE IF NOT EXISTS analytics.derived_kafka
(
    schema_version UInt16,
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    plugin String,
    plugin_version String,
    kind String,
    analysis_id String,
    metric String,
    label String,
    window_start_ns Int64,
    window_end_ns Int64,
    computed_at_ns Int64,
    value Nullable(Float64),
    unit String,
    attributes Map(String, String)
)
ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'kafka:9092',
    kafka_topic_list = 'wearables-derived-v1',
    kafka_group_name = 'clickhouse-derived-v1',
    kafka_format = 'JSONEachRow',
    kafka_handle_error_mode = 'stream',
    kafka_commit_on_select = 0,
    kafka_flush_interval_ms = 7500;

-- Why a message is not stored, or '' for a valid one. Both views below use it, so each
-- message is either stored or listed in telemetry_sink_rejects.
CREATE OR REPLACE FUNCTION derived_reject_reason AS
    (error, version, scope, dataset, patient, plugin, kind, analysis, metric, starts, ends, computed, value) -> multiIf(
    error != '', 'invalid JSON or column type',
    version != 1, 'unsupported schema_version',
    scope = toUUID('00000000-0000-0000-0000-000000000000')
        OR dataset = toUUID('00000000-0000-0000-0000-000000000000'), 'missing scope_id or dataset_id',
    NOT match(plugin, '^[a-z][a-z0-9-]{1,38}$'), 'invalid plugin name',
    kind NOT IN ('result', 'warning', 'status', 'config_change'), 'unknown kind',
    -- Only a configuration change concerns no patient.
    (patient = toUUID('00000000-0000-0000-0000-000000000000')) != (kind = 'config_change'),
        'patient_id does not fit the kind',
    metric = '' OR (analysis = '' AND kind = 'result'), 'missing metric or analysis_id',
    -- Values before 2000 are seconds or milliseconds sent as nanoseconds.
    starts < 946684800000000000 OR ends < starts, 'invalid window',
    -- A time far in the future would block every later correction.
    computed < 946684800000000000 OR computed > toUnixTimestamp64Nano(now64(9)) + 86400000000000,
        'invalid computed_at_ns',
    kind = 'result' AND NOT ifNull(isFinite(value), false), 'result without a value',
    '');

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.derived_kafka_rejects
TO analytics.telemetry_sink_rejects
AS SELECT
    _topic AS topic,
    _partition AS partition,
    _offset AS offset,
    derived_reject_reason(_error, schema_version, scope_id, dataset_id, patient_id, plugin, kind,
        analysis_id, metric, window_start_ns, window_end_ns, computed_at_ns, value) AS reason
FROM analytics.derived_kafka
WHERE reason != '';

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.derived_kafka_landing
TO analytics.derived_metrics
AS SELECT
    scope_id, dataset_id, patient_id, plugin, kind, analysis_id, metric, label,
    window_start_ns, window_end_ns, computed_at_ns, plugin_version, value, unit, attributes
FROM analytics.derived_kafka
WHERE derived_reject_reason(_error, schema_version, scope_id, dataset_id, patient_id, plugin, kind,
    analysis_id, metric, window_start_ns, window_end_ns, computed_at_ns, value) = '';
