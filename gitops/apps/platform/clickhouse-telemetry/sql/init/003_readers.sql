-- One row per point, deduplicated by ReplacingMergeTree in typed-topic arrival order, like
-- InfluxDB's last write wins: the row with the highest typed_offset is kept. A Kafka
-- engine re-read (same offset) changes nothing; a delivery produced again at a later
-- offset replaces the point. Every ORDER BY column is fixed for a logical row.
CREATE TABLE IF NOT EXISTS analytics.telemetry_points
(
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    measurement LowCardinality(String),
    storage_time_ns Int64 CODEC(DoubleDelta, ZSTD),
    point_id UUID,
    point_tags Map(LowCardinality(String), String) CODEC(ZSTD),
    -- Each field as db_lord's JSON value.
    fields Map(LowCardinality(String), String) CODEC(ZSTD),
    -- The numeric "value" field, or NaN; dashboards read it without the map.
    value Float64 CODEC(Gorilla, ZSTD),
    typed_offset UInt64 CODEC(Delta, ZSTD)
)
ENGINE = ReplacingMergeTree(typed_offset)
PARTITION BY toYYYYMM(fromUnixTimestamp64Nano(storage_time_ns, 'UTC'))
ORDER BY (scope_id, dataset_id, patient_id, measurement, storage_time_ns, point_id)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- Expands an event's typed field maps into (name, value_json, value_number).
-- t_ingested always comes from landed_at.
CREATE OR REPLACE FUNCTION telemetry_field_values AS (landed, i, u, f, b, s) -> arrayConcat(
    arrayMap((k, v) -> (k, toString(v), toFloat64(v)),
        mapKeys(mapUpdate(i, map('t_ingested', toUnixTimestamp64Nano(landed)))),
        mapValues(mapUpdate(i, map('t_ingested', toUnixTimestamp64Nano(landed))))),
    arrayMap((k, v) -> (k, toString(v), toFloat64(v)),
        mapKeys(mapFilter((k, v) -> k != 't_ingested', u)),
        mapValues(mapFilter((k, v) -> k != 't_ingested', u))),
    arrayMap((k, v) -> (k, toJSONString(v), v),
        mapKeys(mapFilter((k, v) -> k != 't_ingested', f)),
        mapValues(mapFilter((k, v) -> k != 't_ingested', f))),
    arrayMap((k, v) -> (k, if(v, 'true', 'false'), nan),
        mapKeys(mapFilter((k, v) -> k != 't_ingested', b)),
        mapValues(mapFilter((k, v) -> k != 't_ingested', b))),
    arrayMap((k, v) -> (k, toJSONString(v), nan),
        mapKeys(mapFilter((k, v) -> k != 't_ingested', s)),
        mapValues(mapFilter((k, v) -> k != 't_ingested', s)))
);

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_points_feed
TO analytics.telemetry_points AS
SELECT
    scope_id, dataset_id, patient_id, measurement, storage_time_ns, point_id, tags AS point_tags,
    CAST(mapFromArrays(arrayMap(x -> x.1, field_values), arrayMap(x -> x.2, field_values)),
        'Map(LowCardinality(String), String)') AS fields,
    if(arrayExists(x -> x.1 = 'value', field_values), arrayFirst(x -> x.1 = 'value', field_values).3, nan) AS value,
    typed_offset
FROM (
    SELECT *, telemetry_field_values(landed_at, integer_fields,
        unsigned_fields, float_fields, boolean_fields, string_fields) AS field_values
    FROM analytics.telemetry_events
);

CREATE OR REPLACE VIEW analytics.deduplicated_points
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    scope_id, dataset_id, patient_id, storage_time_ns, measurement, point_id, point_tags, fields, value
FROM analytics.telemetry_points FINAL;

CREATE ROLE IF NOT EXISTS telemetry_db_lord;
GRANT SELECT ON analytics.deduplicated_points TO telemetry_db_lord;
