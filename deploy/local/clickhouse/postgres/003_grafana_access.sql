CREATE TABLE IF NOT EXISTS telemetry.grafana_access_policy (
    scope_id uuid PRIMARY KEY,
    mode text NOT NULL DEFAULT 'approved_staff'
        CHECK (mode IN ('approved_staff', 'patient_grants'))
);

CREATE OR REPLACE VIEW telemetry.grafana_staff AS
SELECT id AS user_id
FROM public.control_users
WHERE status = 'approved' AND (is_admin OR roles @> '["practitioner"]'::jsonb);

CREATE OR REPLACE VIEW telemetry.grafana_patients AS
SELECT s.scope_id, s.subject_key, s.patient_id, p.mode AS access_mode
FROM telemetry.subject s
JOIN telemetry.grafana_access_policy p ON p.scope_id = s.scope_id;

CREATE OR REPLACE VIEW telemetry.grafana_grants AS
SELECT user_id, scope_id, subject_key
FROM telemetry.dashboard_grant
WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > statement_timestamp());

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'telemetry_grafana_catalog') THEN
        CREATE ROLE telemetry_grafana_catalog NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA telemetry TO telemetry_grafana_catalog;
GRANT SELECT ON telemetry.grafana_staff, telemetry.grafana_patients, telemetry.grafana_grants
TO telemetry_grafana_catalog;
