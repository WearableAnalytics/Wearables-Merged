CREATE DATABASE IF NOT EXISTS research_release;

CREATE TABLE IF NOT EXISTS research_release.participant_day
(
    generation_id UUID,
    scope_id UUID,
    cohort_id UUID,
    participant_key UUID,
    metric_id UInt32,
    metric_version UInt32,
    source_policy_version UInt32,
    calendar_policy_version UInt32,
    relative_day Int32,
    calendar_day Date32,
    numerator Nullable(Float64),
    denominator Nullable(Float64),
    valid_samples UInt32,
    expected_samples Nullable(UInt32),
    excluded_samples UInt32,
    source_keys Array(UUID),
    is_valid Bool,
    CONSTRAINT finite_feature CHECK isFinite(coalesce(numerator, 0)) AND isFinite(coalesce(denominator, 0)),
    CONSTRAINT valid_feature CHECK NOT is_valid OR (
        numerator IS NOT NULL AND denominator > 0 AND valid_samples > 0
    )
)
ENGINE = MergeTree
ORDER BY (
    generation_id, cohort_id, metric_id, metric_version, source_policy_version,
    calendar_policy_version, participant_key, relative_day
)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1;

CREATE ROLE IF NOT EXISTS research_projection_builder;
GRANT SELECT, INSERT ON research_release.participant_day TO research_projection_builder;

CREATE ROLE IF NOT EXISTS research_read_gateway;

CREATE TABLE IF NOT EXISTS research_release.participant_day_snapshot
ENGINE = MergeTree
PARTITION BY snapshot_id
ORDER BY (
    snapshot_id, cohort_id, metric_id, metric_version, source_policy_version,
    calendar_policy_version, participant_key, relative_day
)
SETTINGS fsync_after_insert = 1, fsync_part_directory = 1
AS SELECT toUUID('00000000-0000-0000-0000-000000000000') AS snapshot_id, *
FROM research_release.participant_day
LIMIT 0;

CREATE OR REPLACE VIEW research_release.cohort_participant_day
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    snapshot_id AS generation_id, scope_id, cohort_id, participant_key, metric_id, metric_version,
    source_policy_version, calendar_policy_version, relative_day, calendar_day,
    valid_samples, expected_samples, excluded_samples,
    if(is_valid, numerator / nullIf(denominator, 0), NULL) AS daily_value, is_valid
FROM research_release.participant_day_snapshot;

CREATE ROLE IF NOT EXISTS research_release_publisher;
GRANT SELECT ON research_release.participant_day TO research_release_publisher;
GRANT SELECT, INSERT ON research_release.participant_day_snapshot TO research_release_publisher;
GRANT SELECT ON research_release.cohort_participant_day TO research_read_gateway;
