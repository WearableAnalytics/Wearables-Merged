-- Provision the PostgreSQL named collection before applying this template.
-- Substitute the dashboard's scope and dataset UUIDs at installation.
SET allow_get_client_http_header = 1;

CREATE TABLE IF NOT EXISTS analytics.grafana_staff (user_id UUID)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_staff');

CREATE TABLE IF NOT EXISTS analytics.grafana_patients
(scope_id UUID, subject_key UUID, patient_id UUID, access_mode String)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_patients');

CREATE TABLE IF NOT EXISTS analytics.grafana_grants
(user_id UUID, scope_id UUID, subject_key UUID)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_grants');

CREATE OR REPLACE VIEW analytics.grafana_telemetry
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
WITH toUUIDOrNull(getClientHTTPHeader('X-Grafana-User')) AS viewer
SELECT
    p.patient_id,
    fromUnixTimestamp64Nano(f.storage_time_ns, 'UTC') AS event_time,
    f.measurement,
    f.point_tags['source-key'] AS source_key,
    f.point_id,
    f.field_name,
    f.value_json
FROM analytics.compatibility_fields AS f
INNER JOIN analytics.grafana_patients AS p
    ON p.scope_id = f.scope_id AND p.subject_key = f.subject_key
WHERE
    f.scope_id = toUUID('__SCOPE_UUID__')
    AND f.dataset_id = toUUID('__DATASET_UUID__')
    AND p.scope_id = toUUID('__SCOPE_UUID__')
    AND viewer IN (SELECT user_id FROM analytics.grafana_staff WHERE user_id = viewer)
    AND (
        p.access_mode = 'approved_staff'
        OR f.subject_key IN (
            SELECT subject_key FROM analytics.grafana_grants
            WHERE scope_id = toUUID('__SCOPE_UUID__') AND user_id = viewer
        )
    )
    AND (f.field_name = 'value' OR (
        f.measurement IN ('workout', 'workout-elapsed-time')
        AND f.field_name IN ('input_unit', 'period_start', 'period_end', 'source_name',
            'type', 'duration', 'distance', 'calories')
    ));

CREATE ROLE IF NOT EXISTS telemetry_grafana_read;
GRANT SELECT ON analytics.grafana_telemetry TO telemetry_grafana_read;
CREATE SETTINGS PROFILE IF NOT EXISTS telemetry_grafana_readonly
SETTINGS readonly = 1 CONST, allow_get_client_http_header = 1 CONST,
    max_execution_time = 10 CHANGEABLE_IN_READONLY, use_query_cache = 0 CONST
TO telemetry_grafana_read;

CREATE USER IF NOT EXISTS telemetry_grafana IDENTIFIED WITH sha256_password BY {grafana:String};
ALTER USER telemetry_grafana IDENTIFIED WITH sha256_password BY {grafana:String};
GRANT telemetry_grafana_read TO telemetry_grafana;
