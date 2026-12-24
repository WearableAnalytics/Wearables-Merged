-- Read access of one plugin to its own results: only this view, only its rows. One patient:
-- analytics.__LOGIN__(patient = '<uuid>'), which reads no rows of others. Everyone: patient = 'all'.
-- Changed settings: the UUID with only zeros. Anything else, also an empty text, finds nothing.
-- Unlike analytics.grafana_derived it also has configuration changes. A window that was
-- computed again shows only the newest computation (derived-message.md).
CREATE OR REPLACE VIEW analytics.__LOGIN__
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * EXCEPT (computed_at_ns, newest_ns) FROM
(
    SELECT
        patient_id, plugin_version, kind, analysis_id, metric, label,
        fromUnixTimestamp64Nano(window_start_ns, 'UTC') AS window_start,
        fromUnixTimestamp64Nano(window_end_ns, 'UTC') AS window_end,
        fromUnixTimestamp64Nano(computed_at_ns, 'UTC') AS computed_at,
        value, unit, attributes, computed_at_ns,
        maxIf(computed_at_ns, kind IN ('result', 'warning'))
            OVER (PARTITION BY patient_id, analysis_id, window_end_ns) AS newest_ns
    FROM analytics.derived_metrics FINAL
    WHERE scope_id = toUUID('__SCOPE_UUID__')
        AND dataset_id = toUUID('__DATASET_UUID__')
        AND plugin = '__PLUGIN__'
        AND ({patient:String} = 'all' OR patient_id = toUUIDOrNull({patient:String}))
)
WHERE kind NOT IN ('result', 'warning') OR computed_at_ns = newest_ns;

CREATE USER IF NOT EXISTS __LOGIN__ IDENTIFIED WITH sha256_password BY {password:String};
ALTER USER __LOGIN__ IDENTIFIED WITH sha256_password BY {password:String}
    SETTINGS readonly = 2, max_execution_time = 300, max_memory_usage = 1000000000;
GRANT SELECT ON analytics.__LOGIN__ TO __LOGIN__;
