-- One row per point, deduplicated by ReplacingMergeTree in typed-topic arrival order, like
-- InfluxDB's last write wins: the row with the highest typed_offset is kept. A Kafka
-- engine re-read (same offset) changes nothing; a delivery produced again at a later
-- offset replaces the point. Unresolved events are left out; repairs add their rows with
-- the repaired subject. Every ORDER BY column is fixed for a logical row.
CREATE TABLE IF NOT EXISTS analytics.telemetry_points
(
    scope_id UUID,
    dataset_id UUID,
    subject_key UUID,
    measurement LowCardinality(String),
    storage_time_ns Int64 CODEC(DoubleDelta, ZSTD),
    point_id UUID,
    point_tags Map(LowCardinality(String), String) CODEC(ZSTD),
    -- Each field as db_lord's JSON value.
    fields Map(LowCardinality(String), String) CODEC(ZSTD),
    -- The numeric "value" field, or NaN; dashboards read it without the map.
    value Float64 CODEC(Gorilla, ZSTD),
    -- The repaired delivery, or the nil UUID for points that landed resolved.
    repaired_delivery_id UUID,
    typed_offset UInt64 CODEC(Delta, ZSTD)
)
ENGINE = ReplacingMergeTree(typed_offset)
PARTITION BY toYYYYMM(fromUnixTimestamp64Nano(storage_time_ns, 'UTC'))
ORDER BY (scope_id, dataset_id, subject_key, measurement, storage_time_ns, point_id)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

-- Expands an event's typed field maps into (name, value_json, value_number).
-- Events from the line-protocol adapter (generated = true) get t_ingested from landed_at.
CREATE OR REPLACE FUNCTION telemetry_field_values AS (generated, landed, i, u, f, b, s) -> arrayConcat(
    arrayMap((k, v) -> (k, toString(v), toFloat64(v)),
        mapKeys(if(generated, mapUpdate(i, map('t_ingested', toUnixTimestamp64Nano(landed))), i)),
        mapValues(if(generated, mapUpdate(i, map('t_ingested', toUnixTimestamp64Nano(landed))), i))),
    arrayMap((k, v) -> (k, toString(v), toFloat64(v)),
        mapKeys(if(generated, mapFilter((k, v) -> k != 't_ingested', u), u)),
        mapValues(if(generated, mapFilter((k, v) -> k != 't_ingested', u), u))),
    arrayMap((k, v) -> (k, toJSONString(v), v),
        mapKeys(if(generated, mapFilter((k, v) -> k != 't_ingested', f), f)),
        mapValues(if(generated, mapFilter((k, v) -> k != 't_ingested', f), f))),
    arrayMap((k, v) -> (k, if(v, 'true', 'false'), nan),
        mapKeys(if(generated, mapFilter((k, v) -> k != 't_ingested', b), b)),
        mapValues(if(generated, mapFilter((k, v) -> k != 't_ingested', b), b))),
    arrayMap((k, v) -> (k, toJSONString(v), nan),
        mapKeys(if(generated, mapFilter((k, v) -> k != 't_ingested', s), s)),
        mapValues(if(generated, mapFilter((k, v) -> k != 't_ingested', s), s)))
);

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_points_feed
TO analytics.telemetry_points AS
SELECT
    scope_id, dataset_id, subject_key, measurement, storage_time_ns, point_id, tags AS point_tags,
    CAST(mapFromArrays(arrayMap(x -> x.1, field_values), arrayMap(x -> x.2, field_values)),
        'Map(LowCardinality(String), String)') AS fields,
    if(arrayExists(x -> x.1 = 'value', field_values), arrayFirst(x -> x.1 = 'value', field_values).3, nan) AS value,
    toUUID('00000000-0000-0000-0000-000000000000') AS repaired_delivery_id, typed_offset
FROM (
    SELECT *, telemetry_field_values(source_generation IS NOT NULL, landed_at, integer_fields,
        unsigned_fields, float_fields, boolean_fields, string_fields) AS field_values
    FROM analytics.telemetry_events
    WHERE identity_quality = 'resolved'
);

-- Copies a repaired delivery's point under the repaired subject. Unresolved events carry
-- the nil subject, so the join reads only that range of the landing table.
CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_points_repair_feed
TO analytics.telemetry_points AS
SELECT
    scope_id, dataset_id, subject_key, measurement, storage_time_ns, point_id, point_tags,
    CAST(mapFromArrays(arrayMap(x -> x.1, field_values), arrayMap(x -> x.2, field_values)),
        'Map(LowCardinality(String), String)') AS fields,
    if(arrayExists(x -> x.1 = 'value', field_values), arrayFirst(x -> x.1 = 'value', field_values).3, nan) AS value,
    repaired_delivery_id, typed_offset
FROM (
    SELECT
        e.scope_id AS scope_id, e.dataset_id AS dataset_id, r.subject_key AS subject_key,
        e.measurement AS measurement, e.storage_time_ns AS storage_time_ns, e.point_id AS point_id,
        e.tags AS point_tags,
        telemetry_field_values(e.source_generation IS NOT NULL, e.landed_at, e.integer_fields,
            e.unsigned_fields, e.float_fields, e.boolean_fields, e.string_fields) AS field_values,
        e.delivery_id AS repaired_delivery_id, e.typed_offset AS typed_offset
    FROM analytics.telemetry_identity_repairs AS r
    INNER JOIN (
        SELECT scope_id, dataset_id, delivery_id, assumeNotNull(receipt_id) AS receipt_id, measurement,
            storage_time_ns, point_id, tags, integer_fields, unsigned_fields, float_fields,
            boolean_fields, string_fields, source_generation, landed_at, typed_offset
        FROM analytics.telemetry_events AS u
        WHERE u.subject_key = toUUID('00000000-0000-0000-0000-000000000000')
            AND u.identity_quality = 'unresolved' AND u.receipt_id IS NOT NULL
    ) AS e
    ON e.scope_id = r.scope_id AND e.dataset_id = r.dataset_id
        AND e.delivery_id = r.delivery_id AND e.receipt_id = r.receipt_id
);

-- The subjects stored under each patient tag value. db_lord filters by these tags and turns
-- them into a subject_key condition, so the read uses the primary key.
CREATE TABLE IF NOT EXISTS analytics.telemetry_selector_subjects
(
    scope_id UUID,
    dataset_id UUID,
    tag LowCardinality(String),
    selector String,
    subject_key UUID
)
ENGINE = ReplacingMergeTree
ORDER BY (scope_id, dataset_id, tag, selector, subject_key)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.telemetry_selector_subjects_feed
TO analytics.telemetry_selector_subjects AS
SELECT DISTINCT scope_id, dataset_id, tag, point_tags[tag] AS selector, subject_key
FROM analytics.telemetry_points
ARRAY JOIN ['device-id', 'device-id-reference', 'patient-id', 'patient_id'] AS tag
WHERE mapContains(point_tags, tag);

-- Points of a delivery with conflicting repairs stay hidden, as before any repair.
CREATE OR REPLACE VIEW analytics.compatibility_points
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    scope_id, dataset_id, subject_key, storage_time_ns, measurement, point_id, point_tags, fields, value
FROM analytics.telemetry_points FINAL
WHERE repaired_delivery_id = toUUID('00000000-0000-0000-0000-000000000000')
    OR (scope_id, dataset_id, repaired_delivery_id) NOT IN (
        SELECT scope_id, dataset_id, delivery_id FROM analytics.telemetry_conflicting_repairs
    );

CREATE ROLE IF NOT EXISTS telemetry_db_lord;
GRANT SELECT ON analytics.compatibility_points TO telemetry_db_lord;
GRANT SELECT ON analytics.telemetry_selector_subjects TO telemetry_db_lord;
