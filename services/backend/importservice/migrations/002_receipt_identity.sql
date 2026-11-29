-- Expose identity for one normalized projection without granting journal access.
CREATE FUNCTION ingestion.receipt_identity(p_record uuid, p_hash text, p_timestamp bigint)
RETURNS TABLE (patient_id text, case_id text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT u.participant_id, u.case_id
    FROM ingestion.records r
    JOIN ingestion.uploads u ON u.id = r.first_upload_id
    WHERE r.id = p_record AND r.outcome = 'normalized'
        AND r.output_sha256 = p_hash AND r.timestamp_ns = p_timestamp
$$;
REVOKE ALL ON FUNCTION ingestion.receipt_identity(uuid, text, bigint) FROM PUBLIC;

-- Storage observation picks the unconfirmed records that are due, oldest first.
-- Without this index each pass scans and sorts the whole records table.
-- On a large table, create it beforehand with CREATE INDEX CONCURRENTLY under the
-- same name and definition; this statement then leaves it in place.
CREATE INDEX IF NOT EXISTS ingestion_records_observation_due ON ingestion.records (next_observation_at)
    WHERE outcome = 'normalized' AND confirmed_at IS NULL;
