-- Build telemetry_events rows from staged readings, as the importer, mapper and adapter would.
-- Per-type tags and constants come from rows that went through the real pipeline (wearables_bench.templates).
INSERT INTO analytics.telemetry_events (
    schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, patient_id,
    event_time_ns, storage_time_ns, interval_start_ns, interval_end_ns, time_precision, measurement,
    tags, float_fields, string_fields, provider, native_writer_id, collector_id, measuring_device_id,
    mapping_version, source_generation, source_partition, source_offset, source_row, source_row_count,
    typed_partition, typed_offset
)
WITH
    lower(hex(SHA256(concat(patient, r.source_id)))) AS source_key,
    lower(hex(SHA256(concat(patient, r.source_id, r.record_id)))) AS record_sha,
    toUUID(UUIDNumToString(sipHash128(patient, r.record_id))) AS observation,
    toUnixTimestamp(r.start) + shift AS start_s,
    toUnixTimestamp(r.end) + shift AS end_s,
    end_s > start_s AS lasting,
    intDiv(abs(r.offset_min), 60) AS offset_hours,
    concat(
        if(r.offset_min < 0, '-', '+'), leftPad(toString(offset_hours), 2, '0'), ':',
        leftPad(toString(abs(r.offset_min) % 60), 2, '0')
    ) AS utc_offset
SELECT
    1,
    toUUID(UUIDNumToString(sipHash128('delivery', patient, r.record_id))),
    observation,
    toUUID(UUIDNumToString(sipHash128(patient, t.measurement, source_key, start_s))),
    t.scope_id,
    t.dataset_id,
    toUUID(patient),
    if(lasting, end_s, start_s) * 1000000000,
    start_s * 1000000000,
    if(lasting, start_s * 1000000000, NULL),
    if(lasting, end_s * 1000000000, NULL),
    'ns',
    t.measurement,
    mapUpdate(t.tags, map(
        'device-id-reference', concat('Patient/', patient), 'device-id', patient,
        'source-device-id', r.collector_id, 'source-key', source_key, 'ingestion-source', source_key
    )),
    map('value', r.value * t.factor, 'input_value', r.value),
    mapFilter((k, v) -> v != '', mapUpdate(t.strings, map(
        'source_record_id', r.record_id,
        'source_device_id', r.source_device_id,
        'source_platform', r.source_platform,
        'source_id', r.source_id,
        'source_name', r.source_name,
        'collector_id', r.collector_id,
        'local_utc_offset', utc_offset,
        'period_start', if(lasting, formatDateTime(toDateTime(start_s, 'UTC'), '%Y-%m-%dT%H:%i:%SZ'), ''),
        'period_end', if(lasting, formatDateTime(toDateTime(end_s, 'UTC'), '%Y-%m-%dT%H:%i:%SZ'), ''),
        'workout_activity_type', upper(r.activity),
        'ingestion_record_id', toString(observation),
        'ingestion_upload_id', UUIDNumToString(sipHash128(patient, r.source_id, r.sync_time)),
        'ingestion_raw_sha256', lower(hex(SHA256(concat(patient, r.source_id, toString(r.sync_time))))),
        'ingestion_input_sha256', record_sha,
        'ingestion_output_sha256', lower(hex(SHA256(record_sha)))
    ))),
    r.source_platform,
    source_key,
    r.collector_id,
    nullIf(r.source_device_id, ''),
    t.strings['ingestion_mapper_version'],
    'bulk-load',
    0,
    r.number,
    0,
    1,
    0,
    r.number
FROM wearables_bench.readings AS r
INNER JOIN wearables_bench.patients AS p ON p.persona = r.patient_id AND p.batch = {batch:UInt32}
INNER JOIN wearables_bench.templates AS t ON t.type = r.type
WHERE r.patient_id IN (SELECT persona FROM wearables_bench.patients WHERE batch = {batch:UInt32})
