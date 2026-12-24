-- Plugin results: which messages are valid, and how a recomputation replaces a result.
SELECT throwIf(count() != 0, 'Results table must start empty') FROM analytics.derived_metrics;

CREATE TEMPORARY TABLE checks AS
    SELECT name, expected, derived_reject_reason(error, version, toUUID(scope),
        toUUID('da000000-0000-0000-0000-000000000000'), toUUID(patient), plugin, kind, analysis, 'acrophase_hours',
        starts, ends, if(computed = 0, toUnixTimestamp64Nano(now64(9)), computed), value) AS reason
    FROM values('name String, expected String, error String, version UInt16, scope String, patient String,
        plugin String, kind String, analysis String, starts Int64, ends Int64, computed Int64, value Nullable(Float64)',
     ('valid result', '', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 15.6),
     ('warning without a value', '', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'warning', '', 1735689600000000000, 1736294400000000000, 0, NULL),
     ('configuration change', '', '', 1, '50000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-000000000000', 'chrono-wear', 'config_change', '', 1735689600000000000, 1735689600000000000, 0, NULL),
     ('broken JSON', 'invalid JSON or column type', 'Cannot parse', 0, '00000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-000000000000', '', '', '', 0, 0, 0, NULL),
     ('other version', 'unsupported schema_version', '', 2, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 1),
     ('no scope', 'missing scope_id or dataset_id', '', 1, '00000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 1),
     ('plugin name', 'invalid plugin name', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'Chrono Wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 1),
     ('kind', 'unknown kind', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'note', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 1),
     ('result without patient', 'patient_id does not fit the kind', '', 1, '50000000-0000-0000-0000-000000000000', '00000000-0000-0000-0000-000000000000', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, 1),
     ('no analysis', 'missing metric or analysis_id', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', '', 1735689600000000000, 1736294400000000000, 0, 1),
     ('milliseconds', 'invalid window', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000, 1736294400000, 0, 1),
     ('reversed window', 'invalid window', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1736294400000000000, 1735689600000000000, 0, 1),
     ('far future', 'invalid computed_at_ns', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 4102444800000000000, 1),
     ('no value', 'result without a value', '', 1, '50000000-0000-0000-0000-000000000000', '5b000000-0000-0000-0000-000000000001', 'chrono-wear', 'result', 'cosinor-hr', 1735689600000000000, 1736294400000000000, 0, NULL));
SELECT name, reason, expected FROM checks WHERE reason != expected;
SELECT throwIf(count() != 14 OR countIf(reason != expected) != 0, 'Unexpected reject reasons, listed above') FROM checks;

-- The newest computation wins, whatever the arrival order and plugin version.
INSERT INTO analytics.derived_metrics (scope_id, dataset_id, patient_id, plugin, plugin_version, kind,
    analysis_id, metric, window_start_ns, window_end_ns, computed_at_ns, value)
SELECT '50000000-0000-0000-0000-000000000000', 'da000000-0000-0000-0000-000000000000',
    '5b000000-0000-0000-0000-000000000001', 'chrono-wear', version, 'result', 'cosinor-hr', 'acrophase_hours',
    1735689600000000000, 1736294400000000000, 1736294400000000000 + age, value
FROM values('version String, age Int64, value Float64', ('0.2.0', 2, 15.5), ('0.1.0', 1, 14.0), ('0.2.0', 2, 15.5));
SELECT throwIf(count() != 1 OR any(value) != 15.5 OR any(plugin_version) != '0.2.0',
    'A result must be stored once, with its newest computation')
FROM analytics.derived_metrics FINAL;
