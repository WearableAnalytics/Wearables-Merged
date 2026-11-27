INSERT INTO analytics.telemetry_events
    (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, subject_key,
     event_time_ns, storage_time_ns, time_precision, identity_quality, measurement, string_fields,
     source_generation, source_row, source_row_count, typed_partition, typed_offset, landed_at)
SELECT 1, generateUUIDv4(), generateUUIDv4(), generateUUIDv4(), generateUUIDv4(),
    generateUUIDv4(), generateUUIDv4(), 1735689600000000000, 1735689600000000000, 'ns',
    'resolved', 'landing_fixture', map('t_ingested', 'overridden'),
    'landing-fixture', 0, 1, 0, 0, toDateTime64('2025-02-01 00:00:00.123456', 6, 'UTC');

SELECT throwIf(count() = 0 OR count() != countIf(value_json = '1738368000123456000'),
    'Generated t_ingested must use nanoseconds from the first landed delivery')
FROM analytics.compatibility_fields
WHERE measurement = 'landing_fixture' AND field_name = 't_ingested';
