SELECT throwIf(count() != 0, 'Landing table must start empty')
FROM analytics.telemetry_events;

INSERT INTO analytics.telemetry_events
    (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id,
     subject_key, event_time_ns, storage_time_ns, time_precision, identity_quality,
     measurement, integer_fields, unsigned_fields, boolean_fields, string_fields,
     receipt_id, output_sha256, source_row, source_row_count, typed_partition, typed_offset)
SELECT
    1, toUUID('10000000-0000-0000-0000-000000000001'),
    toUUID('10000000-0000-0000-0000-000000000002'),
    toUUID('10000000-0000-0000-0000-000000000003'),
    toUUID('10000000-0000-0000-0000-000000000004'),
    toUUID('10000000-0000-0000-0000-000000000005'),
    toUUID('10000000-0000-0000-0000-000000000006'),
    1735689600000000001, 1735689600000000001, 'ns', 'resolved',
    'synthetic', map('signed', toInt64('-9223372036854775808')),
    map('unsigned', toUInt64('18446744073709551615')), map('false', false), map('empty', ''),
    toUUID('10000000-0000-0000-0000-000000000002'), unhex(repeat('a', 64)), 0, 1, 0, 2 - number
FROM numbers(2);

SELECT throwIf(count() != 1, 'Replay must produce one delivery')
FROM analytics.telemetry_deliveries
WHERE typed_offset = 1
    AND toUnixTimestamp64Nano(event_at) = 1735689600000000001
    AND integer_fields['signed'] = toInt64('-9223372036854775808')
    AND unsigned_fields['unsigned'] = toUInt64('18446744073709551615')
    AND mapContains(boolean_fields, 'false') AND NOT boolean_fields['false']
    AND mapContains(string_fields, 'empty') AND string_fields['empty'] = '';

SELECT throwIf(count() != 1, 'Receipt view must expose the deduplicated lineage')
FROM analytics.receipt_deliveries
WHERE output_sha256 = repeat('a', 64) AND source_row = 0 AND source_row_count = 1;

EXPLAIN indexes = 1
SELECT count()
FROM analytics.telemetry_events
WHERE scope_id = toUUID('10000000-0000-0000-0000-000000000004')
    AND dataset_id = toUUID('10000000-0000-0000-0000-000000000005')
    AND subject_key = toUUID('10000000-0000-0000-0000-000000000006')
    AND event_at >= toDateTime64('2025-01-01 00:00:00', 9, 'UTC')
    AND event_at < toDateTime64('2025-02-01 00:00:00', 9, 'UTC');
