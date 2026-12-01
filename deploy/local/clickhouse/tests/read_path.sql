-- Read-table semantics: later deliveries replace the point, re-reads do not, repairs
-- become readable and conflicting repairs stay hidden. Run on a fresh volume.
SELECT throwIf(count() != 0, 'Read table must start empty') FROM analytics.telemetry_points;

INSERT INTO analytics.telemetry_events
 (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, subject_key, event_time_ns, storage_time_ns,
  time_precision, identity_quality, measurement, tags, integer_fields, float_fields, string_fields, receipt_id, output_sha256,
  source_generation, source_row, source_row_count, typed_partition, typed_offset, landed_at)
VALUES
 (1,'d0000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a1',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','5b000000-0000-0000-0000-000000000001',
  1735689600000000000,1735689600000000000,'ns','resolved','hr',{'device-id':'p1'},{'t_ingested':5},{'value':60.5},{'unit':'bpm'},
  NULL,NULL,'gen',0,1,0,10,'2025-02-01 00:00:00.000001'),
 (1,'d0000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a1',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','5b000000-0000-0000-0000-000000000001',
  1735689600000000000,1735689600000000000,'ns','resolved','hr',{'device-id':'p1'},{},{'value':61.5},{},
  NULL,NULL,'gen',0,1,0,20,'2025-02-01 00:00:00.000002'),
 (1,'d0000000-0000-0000-0000-0000000000e1','00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-0000000000b1',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','00000000-0000-0000-0000-000000000000',
  1735689601000000000,1735689601000000000,'ns','unresolved','hr',{'device-id':'p2'},{},{'value':70},{},
  'e0000000-0000-0000-0000-000000000001',unhex(repeat('ab',32)),'gen',0,1,1,30,now64()),
 (1,'d0000000-0000-0000-0000-0000000000e1','00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-0000000000b1',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','00000000-0000-0000-0000-000000000000',
  1735689601000000000,1735689601000000000,'ns','unresolved','hr',{'device-id':'p2'},{},{'value':70},{},
  'e0000000-0000-0000-0000-000000000001',unhex(repeat('ab',32)),'gen',0,1,1,31,now64()),
 (1,'d0000000-0000-0000-0000-0000000000e2','00000000-0000-0000-0000-0000000000b2','00000000-0000-0000-0000-0000000000b2',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','00000000-0000-0000-0000-000000000000',
  1735689602000000000,1735689602000000000,'ns','unresolved','hr',{'device-id':'p3'},{},{'value':80},{},
  'e0000000-0000-0000-0000-000000000002',unhex(repeat('cd',32)),'gen',0,1,1,40,now64());
INSERT INTO analytics.telemetry_events
 (schema_version, delivery_id, observation_id, point_id, scope_id, dataset_id, subject_key, event_time_ns, storage_time_ns,
  time_precision, identity_quality, measurement, tags, integer_fields, float_fields, string_fields, source_generation,
  source_row, source_row_count, typed_partition, typed_offset)
VALUES
 (1,'d0000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a1',
  '50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','5b000000-0000-0000-0000-000000000001',
  1735689600000000000,1735689600000000000,'ns','resolved','hr',{'device-id':'p1'},{},{'value':60.5},{'unit':'bpm'},'gen',0,1,0,10);
SELECT throwIf(count() != 2, 'Both unresolved receipts must be listed before repair')
FROM analytics.telemetry_unresolved_receipts;
INSERT INTO analytics.telemetry_identity_repairs (scope_id, dataset_id, delivery_id, receipt_id, subject_key, case_key) VALUES
 ('50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','d0000000-0000-0000-0000-0000000000e1','e0000000-0000-0000-0000-000000000001','5b000000-0000-0000-0000-000000000002','c0000000-0000-0000-0000-000000000002'),
 ('50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','d0000000-0000-0000-0000-0000000000e2','e0000000-0000-0000-0000-000000000002','5b000000-0000-0000-0000-000000000003','c0000000-0000-0000-0000-000000000003');
INSERT INTO analytics.telemetry_identity_repairs (scope_id, dataset_id, delivery_id, receipt_id, subject_key, case_key) VALUES
 ('50000000-0000-0000-0000-000000000000','da000000-0000-0000-0000-000000000000','d0000000-0000-0000-0000-0000000000e2','e0000000-0000-0000-0000-000000000002','5b000000-0000-0000-0000-000000000004','c0000000-0000-0000-0000-000000000004');

SELECT throwIf(count() != 1 OR any(fields) != map('t_ingested', '1738368000000002000', 'value', '61.5')
    OR any(value) != 61.5,
    'The later delivery must replace the point and set t_ingested from its landing time')
FROM analytics.compatibility_points WHERE subject_key = '5b000000-0000-0000-0000-000000000001';

SELECT throwIf(count() != 1 OR any(value) != 70,
    'A single repair must make the delivery readable under the repaired subject')
FROM analytics.compatibility_points WHERE subject_key = '5b000000-0000-0000-0000-000000000002';

SELECT throwIf(count() != 0, 'Conflicting repairs must keep the delivery hidden')
FROM analytics.compatibility_points
WHERE subject_key IN ('5b000000-0000-0000-0000-000000000003', '5b000000-0000-0000-0000-000000000004');

SELECT throwIf(groupArray(toString(delivery_id)) != ['d0000000-0000-0000-0000-0000000000e2'],
    'Only the conflicting delivery stays unresolved')
FROM analytics.telemetry_unresolved_receipts;

SELECT throwIf(count() != 2 OR countIf(output_sha256 = repeat('ab', 32)) != 1,
    'Receipt lookups must hold only receipt rows, with hex hashes')
FROM analytics.receipt_deliveries;

EXPLAIN indexes = 1
SELECT count() FROM analytics.compatibility_points
WHERE scope_id = '50000000-0000-0000-0000-000000000000' AND dataset_id = 'da000000-0000-0000-0000-000000000000'
    AND subject_key = '5b000000-0000-0000-0000-000000000001' AND measurement = 'hr'
    AND storage_time_ns >= 1735689600000000000 AND storage_time_ns < 1735689700000000000;
