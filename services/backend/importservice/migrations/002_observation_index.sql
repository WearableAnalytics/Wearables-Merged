-- Storage observation picks the unconfirmed records that are due, oldest first.
-- Without this index each pass scans and sorts the whole records table.
-- On a large table, create it beforehand with CREATE INDEX CONCURRENTLY under the
-- same name and definition; this statement then leaves it in place.
CREATE INDEX IF NOT EXISTS ingestion_records_observation_due ON ingestion.records (next_observation_at)
    WHERE outcome = 'normalized' AND confirmed_at IS NULL;
