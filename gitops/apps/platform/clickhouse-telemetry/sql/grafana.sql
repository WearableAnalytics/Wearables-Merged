-- Provision the PostgreSQL named collection before applying this template.
-- Substitute the dashboard's scope and dataset UUIDs at installation.
SET allow_get_client_http_header = 1;

CREATE TABLE IF NOT EXISTS analytics.grafana_staff (user_id UUID)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_staff');

CREATE TABLE IF NOT EXISTS analytics.grafana_patients
(scope_id UUID, subject_key Nullable(UUID), patient_id UUID, access_mode String)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_patients');

CREATE TABLE IF NOT EXISTS analytics.grafana_grants
(user_id UUID, scope_id UUID, subject_key UUID)
ENGINE = PostgreSQL(grafana_catalog, schema = 'telemetry', table = 'grafana_grants');

-- Parameterized by the dashboard's patient: analytics.grafana_telemetry(patient = '<uuid>').
-- The patient and storage_time_ns stay primary key filters, so
-- panel filters use the primary key of analytics.telemetry_points. One row per point;
-- only the value and the workout table's fields are exposed.
CREATE OR REPLACE VIEW analytics.grafana_telemetry
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
WITH toUUIDOrNull(getClientHTTPHeader('X-Grafana-User')) AS viewer
SELECT
    toUUIDOrNull({patient:String}) AS patient_id,
    p.storage_time_ns AS storage_time_ns,
    fromUnixTimestamp64Nano(p.storage_time_ns, 'UTC') AS event_time,
    p.measurement AS measurement,
    p.point_tags['source-key'] AS source_key,
    p.point_id AS point_id,
    if(isFinite(p.value), p.value, NULL) AS value_number,
    JSONExtractString(p.fields['type']) AS workout_type,
    JSONExtractString(p.fields['input_unit']) AS input_unit,
    JSONExtractString(p.fields['source_name']) AS source_name,
    JSONExtractString(p.fields['period_start']) AS period_start,
    JSONExtractString(p.fields['period_end']) AS period_end,
    toFloat64OrNull(p.fields['duration']) AS duration,
    toFloat64OrNull(p.fields['distance']) AS distance,
    toFloat64OrNull(p.fields['calories']) AS calories
FROM analytics.deduplicated_points AS p
WHERE
    p.scope_id = toUUID('__SCOPE_UUID__')
    AND p.dataset_id = toUUID('__DATASET_UUID__')
    AND viewer IN (SELECT user_id FROM analytics.grafana_staff WHERE user_id = viewer)
    AND p.patient_id IN (
        SELECT patient_id FROM analytics.grafana_patients
        WHERE scope_id = toUUID('__SCOPE_UUID__') AND patient_id = toUUIDOrNull({patient:String})
            AND (access_mode = 'approved_staff' OR subject_key IN (
                SELECT subject_key FROM analytics.grafana_grants
                WHERE scope_id = toUUID('__SCOPE_UUID__') AND user_id = viewer
            ))
    );

-- Plugin results of the dashboard's patient, with the access rules of grafana_telemetry:
-- analytics.grafana_derived(patient = '<uuid>'). Filter on plugin, and on kind = 'result' for
-- values. A window that was computed again, for example because data arrived late, shows only
-- the newest computation: an earlier warning or result of it is left out (derived-message.md).
CREATE OR REPLACE VIEW analytics.grafana_derived
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
WITH toUUIDOrNull(getClientHTTPHeader('X-Grafana-User')) AS viewer
SELECT * EXCEPT (computed_at_ns, newest_ns) FROM
(
    SELECT
        d.patient_id AS patient_id,
        d.plugin AS plugin,
        d.plugin_version AS plugin_version,
        d.kind AS kind,
        d.analysis_id AS analysis_id,
        d.metric AS metric,
        d.label AS label,
        fromUnixTimestamp64Nano(d.window_start_ns, 'UTC') AS window_start,
        fromUnixTimestamp64Nano(d.window_end_ns, 'UTC') AS window_end,
        fromUnixTimestamp64Nano(d.computed_at_ns, 'UTC') AS computed_at,
        d.value AS value,
        d.unit AS unit,
        d.attributes AS attributes,
        d.computed_at_ns AS computed_at_ns,
        maxIf(d.computed_at_ns, d.kind IN ('result', 'warning'))
            OVER (PARTITION BY d.plugin, d.analysis_id, d.window_end_ns) AS newest_ns
    FROM analytics.derived_metrics AS d FINAL
    WHERE
        d.scope_id = toUUID('__SCOPE_UUID__')
        AND d.dataset_id = toUUID('__DATASET_UUID__')
        AND viewer IN (SELECT user_id FROM analytics.grafana_staff WHERE user_id = viewer)
        AND d.patient_id IN (
            SELECT patient_id FROM analytics.grafana_patients
            WHERE scope_id = toUUID('__SCOPE_UUID__') AND patient_id = toUUIDOrNull({patient:String})
                AND (access_mode = 'approved_staff' OR subject_key IN (
                    SELECT subject_key FROM analytics.grafana_grants
                    WHERE scope_id = toUUID('__SCOPE_UUID__') AND user_id = viewer
                ))
        )
)
WHERE kind NOT IN ('result', 'warning') OR computed_at_ns = newest_ns;

-- The patients that the viewer can select in the dashboards.
CREATE OR REPLACE VIEW analytics.grafana_viewable_patients
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
WITH toUUIDOrNull(getClientHTTPHeader('X-Grafana-User')) AS viewer
SELECT patient_id
FROM analytics.grafana_patients
WHERE scope_id = toUUID('__SCOPE_UUID__')
    AND viewer IN (SELECT user_id FROM analytics.grafana_staff WHERE user_id = viewer)
    AND (access_mode = 'approved_staff' OR subject_key IN (
        SELECT subject_key FROM analytics.grafana_grants
        WHERE scope_id = toUUID('__SCOPE_UUID__') AND user_id = viewer
    ));

CREATE ROLE IF NOT EXISTS telemetry_grafana_read;
GRANT SELECT ON analytics.grafana_telemetry TO telemetry_grafana_read;
GRANT SELECT ON analytics.grafana_derived TO telemetry_grafana_read;
GRANT SELECT ON analytics.grafana_viewable_patients TO telemetry_grafana_read;
CREATE SETTINGS PROFILE IF NOT EXISTS telemetry_grafana_readonly
SETTINGS readonly = 1 CONST, allow_get_client_http_header = 1 CONST,
    max_execution_time = 10 CHANGEABLE_IN_READONLY, use_query_cache = 0 CONST
TO telemetry_grafana_read;

CREATE USER IF NOT EXISTS telemetry_grafana IDENTIFIED WITH sha256_password BY {grafana:String};
ALTER USER telemetry_grafana IDENTIFIED WITH sha256_password BY {grafana:String};
GRANT telemetry_grafana_read TO telemetry_grafana;
