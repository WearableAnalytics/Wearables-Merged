-- What analytics.readings keeps of a Kafka message. Runs on a fresh volume.
INSERT INTO analytics.telemetry_messages
    (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, patient_id, event_time_ns,
    storage_time_ns, interval_start_ns, interval_end_ns, time_precision, measurement, tags, integer_fields,
    float_fields, string_fields, collector_id, source_generation, source_row, source_row_count, typed_partition,
    typed_offset)
WITH 1767254400000000000 AS start, 'sha256:1' AS mapping
SELECT 1, generateUUIDv4(), toUUID('00000000-0000-0000-0000-0000000000a1'), generateUUIDv4(),
    toUUID('50000000-0000-0000-0000-000000000000'), toUUID('da000000-0000-0000-0000-000000000000'),
    toUUID('5b000000-0000-0000-0000-000000000001'), start, start, r.1, r.2, 'ns', r.3,
    map('device-id', 'p', 'version', mapping, 'source-key', r.4, 'codeCodingCodeZero', r.3, 'valueUnit', '1',
        'device-model', 'Watch7,1'),
    map('t', 9223372036854775807), map('value', r.5, 'input_value', 2.), r.6, 'phone', 'test', 0, 1, 0, r.7
FROM (SELECT arrayJoin([
    (NULL, NULL, 'heart-rate', repeat('ab', 32), 61.5,
        map('local_utc_offset', '-03:30', 'timestamp_policy', 'explicit-offset', 'ingestion_upload_id', 'x'), 1),
    (start, start + 60000000000, 'steps', repeat('ab', 32), 10., map('local_utc_offset', 'unknown'), 2),
    (start, start + 60000000000, 'steps', repeat('ab', 32), 10., map('local_utc_offset', 'unknown'), 3),
    (start, start + 60000000000, 'steps', repeat('ab', 32), 12., map(), 4),
    (NULL, NULL, 'weight', 'legacy', 80., map(), 5)]) AS r);

SELECT throwIf(count() != 4, 'An exact copy counts once, another value is another reading') FROM analytics.readings FINAL;
SELECT throwIf(ended_at != started_at OR value != 61.5 OR input_value != 2 OR utc_offset_minutes != -210
    OR source_key != unhex(repeat('ab', 32)) OR collector_id != 'phone' OR mapping_version != 'sha256:1'
    OR timestamp_policy != 'explicit-offset' OR attributes != map('device-model', '"Watch7,1"', 't', '9223372036854775807'),
    'Fields must be in their columns, and the others in the attributes')
FROM analytics.readings FINAL WHERE measurement = 'heart-rate';
SELECT throwIf(count() != 2 OR any(ended_at - started_at) != 60 OR countIf(utc_offset_minutes IS NULL) != 2,
    'A lasting reading keeps its end, and an unusable offset is unknown')
FROM analytics.readings FINAL WHERE measurement = 'steps';
SELECT throwIf(any(source_key) != toFixedString('', 32), 'Readings without a source have a zero key')
FROM analytics.readings FINAL WHERE measurement = 'weight';
SELECT throwIf(count() != 3 OR countIf(lasting) != 1 OR countIf(codes != map('codeCodingCodeZero', measurement)) != 0,
    'Codes are kept once per type') FROM analytics.measurement_types FINAL;

-- The same reading with and without the name of its device, and one from another device of the same app.
INSERT INTO analytics.telemetry_messages
    (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, patient_id, event_time_ns,
    storage_time_ns, time_precision, measurement, tags, float_fields, string_fields, source_row, source_row_count,
    typed_partition, typed_offset)
SELECT 1, generateUUIDv4(), generateUUIDv4(), generateUUIDv4(), generateUUIDv4(), generateUUIDv4(),
    toUUID('5b000000-0000-0000-0000-000000000002'), 1767254400000000000, 1767254400000000000, 'ns', 'steps',
    map('source-key', repeat('ab', 32)), map('value', r.1), if(r.2 = '', map(), map('source_device_id', r.2)), 0, 1, 0, r.3
FROM (SELECT arrayJoin([(5000., '', 1), (5000., 'Venu 3', 2), (5000., '', 3), (4000., 'Forerunner', 4)]) AS r);
SELECT throwIf(arraySort(groupArray((value, source_device_id))) != [(4000, 'Forerunner'), (5000, 'Venu 3')],
    'The device name must not make a second reading, nor get lost')
FROM analytics.readings FINAL WHERE patient_id = toUUID('5b000000-0000-0000-0000-000000000002');
