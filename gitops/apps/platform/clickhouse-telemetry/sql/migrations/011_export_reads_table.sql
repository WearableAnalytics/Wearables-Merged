-- Exports remove repeated points themselves, because FINAL in the view needs too much memory for large exports.
GRANT SELECT ON analytics.telemetry_points TO telemetry_db_lord;
