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
