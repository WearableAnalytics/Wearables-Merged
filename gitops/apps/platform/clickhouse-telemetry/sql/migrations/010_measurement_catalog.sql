-- What each patient has, per measurement: field and tag names, data sources and time range.
-- Kept current by every insert, so listing measurements does not scan the readings. Rows
-- are only merged, never removed: after deleting readings, delete their rows here too.
CREATE TABLE IF NOT EXISTS analytics.measurement_catalog
(
    scope_id UUID,
    dataset_id UUID,
    patient_id UUID,
    measurement LowCardinality(String),
    field_keys SimpleAggregateFunction(groupUniqArrayArray, Array(String)),
    tag_keys SimpleAggregateFunction(groupUniqArrayArray, Array(String)),
    source_keys SimpleAggregateFunction(groupUniqArrayArray, Array(String)),
    first_time_ns SimpleAggregateFunction(min, Int64),
    last_time_ns SimpleAggregateFunction(max, Int64)
)
ENGINE = AggregatingMergeTree
ORDER BY (scope_id, dataset_id, patient_id, measurement)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.measurement_catalog_feed
TO analytics.measurement_catalog AS
SELECT
    scope_id, dataset_id, patient_id, measurement,
    groupUniqArrayArray(CAST(mapKeys(fields), 'Array(String)')) AS field_keys,
    groupUniqArrayArray(CAST(mapKeys(point_tags), 'Array(String)')) AS tag_keys,
    groupUniqArrayIf(point_tags['source-key'], mapContains(point_tags, 'source-key')) AS source_keys,
    min(storage_time_ns) AS first_time_ns,
    max(storage_time_ns) AS last_time_ns
FROM analytics.telemetry_points
GROUP BY scope_id, dataset_id, patient_id, measurement;

GRANT SELECT ON analytics.measurement_catalog TO telemetry_db_lord;

-- Existing readings. Repeating this changes nothing, because the columns only merge.
INSERT INTO analytics.measurement_catalog
SELECT
    scope_id, dataset_id, patient_id, measurement,
    groupUniqArrayArray(CAST(mapKeys(fields), 'Array(String)')) AS field_keys,
    groupUniqArrayArray(CAST(mapKeys(point_tags), 'Array(String)')) AS tag_keys,
    groupUniqArrayIf(point_tags['source-key'], mapContains(point_tags, 'source-key')) AS source_keys,
    min(storage_time_ns) AS first_time_ns,
    max(storage_time_ns) AS last_time_ns
FROM analytics.telemetry_points
GROUP BY scope_id, dataset_id, patient_id, measurement;
