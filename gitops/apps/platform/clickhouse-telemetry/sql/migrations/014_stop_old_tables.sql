CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.receipts_feed
TO analytics.receipt_index AS
SELECT
    assumeNotNull(receipt_id) AS receipt_id,
    assumeNotNull(output_sha256) AS output_sha256,
    storage_time_ns, delivery_id, source_row, source_row_count
FROM analytics.telemetry_messages AS e
-- Qualified, because the aliases above shadow the Nullable columns.
WHERE e.receipt_id IS NOT NULL AND e.output_sha256 IS NOT NULL;

-- Stop storing readings in telemetry_events and the tables filled from it. The tables and their data stay.
DROP VIEW IF EXISTS analytics.telemetry_kafka_landing;
