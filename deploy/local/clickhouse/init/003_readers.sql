CREATE OR REPLACE VIEW analytics.compatibility_fields
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
WITH compatibility_points AS (
    SELECT
        scope_id, dataset_id, subject_key, storage_time_ns, measurement, tags, point_id, typed_offset,
        if(source_generation IS NULL, integer_fields,
            mapUpdate(integer_fields, map('t_ingested', toUnixTimestamp64Nano(landed_at)))) AS signed_fields,
        if(source_generation IS NULL, unsigned_fields,
            mapFilter((k, v) -> k != 't_ingested', unsigned_fields)) AS uint_fields,
        if(source_generation IS NULL, float_fields,
            mapFilter((k, v) -> k != 't_ingested', float_fields)) AS decimal_fields,
        if(source_generation IS NULL, boolean_fields,
            mapFilter((k, v) -> k != 't_ingested', boolean_fields)) AS bool_fields,
        if(source_generation IS NULL, string_fields,
            mapFilter((k, v) -> k != 't_ingested', string_fields)) AS text_fields
    FROM analytics.telemetry_deliveries
    WHERE identity_quality = 'resolved'
), expanded AS (
    SELECT
        scope_id, dataset_id, subject_key, storage_time_ns, measurement, tags, point_id, typed_offset,
        arrayJoin(arrayConcat(
            arrayMap((k, v) -> (k, toString(v)), mapKeys(signed_fields), mapValues(signed_fields)),
            arrayMap((k, v) -> (k, toString(v)), mapKeys(uint_fields), mapValues(uint_fields)),
            arrayMap((k, v) -> (k, toJSONString(v)), mapKeys(decimal_fields), mapValues(decimal_fields)),
            arrayMap((k, v) -> (k, if(v, 'true', 'false')), mapKeys(bool_fields), mapValues(bool_fields)),
            arrayMap((k, v) -> (k, toJSONString(v)), mapKeys(text_fields), mapValues(text_fields))
        )) AS field
    FROM compatibility_points
)
SELECT
    scope_id, dataset_id, subject_key, storage_time_ns, measurement, point_id,
    field.1 AS field_name,
    any(tags) AS point_tags,
    argMax(field.2, typed_offset) AS value_json
FROM expanded
GROUP BY scope_id, dataset_id, subject_key, storage_time_ns, measurement, point_id, field_name;

CREATE OR REPLACE VIEW analytics.manual_deliveries
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT scope_id, dataset_id, delivery_id
FROM analytics.telemetry_deliveries
WHERE source_generation IS NULL AND receipt_id IS NULL;

CREATE ROLE IF NOT EXISTS telemetry_db_lord;
GRANT SELECT ON analytics.compatibility_fields TO telemetry_db_lord;
GRANT SELECT ON analytics.manual_deliveries TO telemetry_db_lord;
