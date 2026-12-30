-- The duplicate rule of analytics.readings. Runs on a fresh volume.
SELECT throwIf(count() != 0, 'The table must start empty') FROM analytics.readings;

INSERT INTO analytics.readings (patient_id, measurement, started_at, ended_at, value, unit, source_key, version)
WITH toUUID('5b000000-0000-0000-0000-000000000001') AS patient, toDateTime64('2026-01-01 08:00:00', 6, 'UTC') AS start,
    unhex(repeat('ab', 32)) AS watch, unhex(repeat('cd', 32)) AS phone
SELECT patient, 'steps', start, start + r.1, r.2, '1', if(r.3 = 'watch', watch, phone), r.4
FROM (SELECT arrayJoin([(60, 10., 'watch', 1), (60, 10., 'watch', 2), (60, 12., 'watch', 3), (120, 10., 'watch', 4),
    (60, 10., 'phone', 5)]) AS r);
-- Sent again later, in another part.
INSERT INTO analytics.readings (patient_id, measurement, started_at, ended_at, value, unit, source_key, version)
VALUES ('5b000000-0000-0000-0000-000000000001', 'steps', '2026-01-01 08:00:00', '2026-01-01 08:01:00', 10, '1',
    unhex(repeat('ab', 32)), 9);

SELECT throwIf(count() != 4, 'Only exact copies count once; another value, end or source is another reading'),
    throwIf(countIf(version = 9) != 1, 'The latest copy must be kept')
FROM analytics.readings FINAL;

OPTIMIZE TABLE analytics.readings FINAL;
SELECT throwIf(count() != 4, 'Merging must remove the copies') FROM analytics.readings;

SELECT throwIf(count() != 1 OR any(first_at) != '2026-01-01 08:00:00' OR arraySort(any(fields)) != ['ended_at', 'input_value', 'record_id',
    'source_key', 'unit', 'value'] OR length(any(source_keys)) != 2, 'The overview must list what the patient has')
FROM analytics.patient_measurements FINAL;
