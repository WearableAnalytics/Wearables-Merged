SELECT
    relative_day,
    count() AS contributing_participants,
    avg(daily_value) AS mean_bpm
FROM research_release.cohort_participant_day
WHERE generation_id = {generation:UUID} AND cohort_id = {cohort:UUID}
    AND metric_id = {metric:UInt32} AND metric_version = {metric_version:UInt32}
    AND source_policy_version = {source_policy:UInt32}
    AND calendar_policy_version = {calendar_policy:UInt32}
    AND relative_day >= 0 AND relative_day < 30 AND is_valid
GROUP BY relative_day
ORDER BY relative_day;
