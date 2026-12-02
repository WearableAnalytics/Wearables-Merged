WITH participant_values AS (
    SELECT cohort_id, participant_key, avg(daily_value) AS participant_mean
    FROM research_release.cohort_participant_day
    WHERE generation_id = {generation:UUID} AND cohort_id IN ({left:UUID}, {right:UUID})
        AND metric_id = {metric:UInt32} AND metric_version = {metric_version:UInt32}
        AND source_policy_version = {source_policy:UInt32}
        AND calendar_policy_version = {calendar_policy:UInt32}
        AND relative_day >= 0 AND relative_day < 30 AND is_valid
    GROUP BY cohort_id, participant_key
    HAVING count() >= {min_days:UInt32}
),
overlap AS (
    SELECT count() AS participants_in_both
    FROM (
        SELECT participant_key
        FROM participant_values
        GROUP BY participant_key
        HAVING uniqExact(cohort_id) = 2
    )
)
SELECT cohort_id, count() AS participants, avg(participant_mean) AS mean_bpm,
    (SELECT participants_in_both FROM overlap) AS eligible_overlap
FROM participant_values
GROUP BY cohort_id
ORDER BY cohort_id;
