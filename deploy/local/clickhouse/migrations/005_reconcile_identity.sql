CREATE TABLE IF NOT EXISTS analytics.telemetry_identity_repairs
(
    scope_id UUID,
    dataset_id UUID,
    delivery_id UUID,
    receipt_id UUID,
    subject_key UUID,
    case_key UUID,
    repaired_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC')
)
ENGINE = ReplacingMergeTree
ORDER BY (scope_id, dataset_id, delivery_id, receipt_id, subject_key, case_key)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE OR REPLACE VIEW analytics.telemetry_source_deliveries AS
SELECT *, event_at
FROM analytics.telemetry_events
ORDER BY typed_partition, typed_offset
LIMIT 1 BY scope_id, dataset_id, delivery_id;

CREATE OR REPLACE VIEW analytics.telemetry_deliveries AS
SELECT d.* REPLACE (
    if(repair.applied AND d.identity_quality = 'unresolved', repair.subject_key, d.subject_key) AS subject_key,
    if(repair.applied AND d.identity_quality = 'unresolved', repair.case_key, d.case_key) AS case_key,
    if(repair.applied AND d.identity_quality = 'unresolved', 'resolved', d.identity_quality) AS identity_quality
)
FROM analytics.telemetry_source_deliveries AS d
LEFT JOIN (
    SELECT scope_id, dataset_id, delivery_id, receipt_id,
        any(subject_key) AS subject_key, any(case_key) AS case_key, true AS applied
    FROM analytics.telemetry_identity_repairs AS r
    GROUP BY scope_id, dataset_id, delivery_id, receipt_id
    HAVING uniqExact(tuple(r.subject_key, r.case_key)) = 1
) AS repair
ON d.scope_id = repair.scope_id AND d.dataset_id = repair.dataset_id
    AND d.delivery_id = repair.delivery_id AND d.receipt_id = repair.receipt_id;

CREATE OR REPLACE VIEW analytics.telemetry_unresolved_receipts
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT scope_id, dataset_id, delivery_id, receipt_id, output_sha256, storage_time_ns,
    tags['device-id-reference'] AS patient_reference, tags['device-id'] AS patient_selector
FROM analytics.telemetry_deliveries
WHERE receipt_id IS NOT NULL AND identity_quality = 'unresolved';

CREATE ROLE IF NOT EXISTS telemetry_identity_repair;
GRANT SELECT ON analytics.telemetry_unresolved_receipts TO telemetry_identity_repair;
GRANT INSERT ON analytics.telemetry_identity_repairs TO telemetry_identity_repair;
