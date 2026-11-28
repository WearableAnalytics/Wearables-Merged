CREATE OR REPLACE FUNCTION telemetry.register_case_identity(p_scope uuid, p_patient uuid, p_case uuid)
RETURNS TABLE (subject_key uuid, case_key uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    registered_subject uuid;
    registered_case uuid;
BEGIN
    PERFORM 1 FROM public.cases c
    WHERE c.id = p_case AND c.patient_id = p_patient
    FOR KEY SHARE;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    INSERT INTO telemetry.subject AS s (scope_id, patient_id)
    VALUES (p_scope, p_patient)
    ON CONFLICT ON CONSTRAINT subject_scope_id_patient_id_key DO UPDATE SET patient_id = EXCLUDED.patient_id
    RETURNING s.subject_key INTO registered_subject;

    INSERT INTO telemetry.case_identity AS c (scope_id, subject_key, case_id, patient_id)
    VALUES (p_scope, registered_subject, p_case, p_patient)
    ON CONFLICT ON CONSTRAINT case_identity_scope_id_case_id_key DO UPDATE
        SET case_id = EXCLUDED.case_id
        WHERE c.subject_key = EXCLUDED.subject_key AND c.patient_id = EXCLUDED.patient_id
    RETURNING c.case_key INTO registered_case;

    IF registered_case IS NOT NULL THEN
        RETURN QUERY SELECT registered_subject, registered_case;
    END IF;
END
$$;
REVOKE ALL ON FUNCTION telemetry.register_case_identity(uuid, uuid, uuid) FROM PUBLIC;
