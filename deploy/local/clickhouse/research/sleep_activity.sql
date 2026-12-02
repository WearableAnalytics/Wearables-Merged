WITH daily AS (
    SELECT participant_key, relative_day, metric_id, daily_value
    FROM research_release.cohort_participant_day
    WHERE generation_id = {generation:UUID} AND cohort_id = {cohort:UUID}
        AND ((metric_id = {sleep:UInt32} AND metric_version = {sleep_version:UInt32})
            OR (metric_id = {activity:UInt32} AND metric_version = {activity_version:UInt32}))
        AND source_policy_version = {source_policy:UInt32}
        AND calendar_policy_version = {calendar_policy:UInt32}
        AND relative_day >= 0 AND relative_day < 30 AND is_valid
)
SELECT
    sleep.participant_key, sleep.relative_day,
    sleep.daily_value AS sleep_minutes, activity.daily_value AS activity_count
FROM (SELECT * FROM daily WHERE metric_id = {sleep:UInt32}) AS sleep
LEFT JOIN (SELECT * FROM daily WHERE metric_id = {activity:UInt32}) AS activity
    USING (participant_key, relative_day)
ORDER BY sleep.participant_key, sleep.relative_day
SETTINGS join_use_nulls = 1;
