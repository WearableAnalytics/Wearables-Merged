-- Keep receipt lookups for 30 days. The importer stops checking a record after
-- INGEST_OBSERVATION_GIVE_UP (default 7 days), well inside this window.
ALTER TABLE analytics.receipt_index ADD COLUMN IF NOT EXISTS landed_at DateTime DEFAULT now();
-- Rows that existed before the column get the time of this migration.
ALTER TABLE analytics.receipt_index MATERIALIZE COLUMN landed_at SETTINGS mutations_sync = 2;
ALTER TABLE analytics.receipt_index MODIFY TTL landed_at + INTERVAL 30 DAY;
