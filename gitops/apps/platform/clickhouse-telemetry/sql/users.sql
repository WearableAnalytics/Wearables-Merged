CREATE USER IF NOT EXISTS telemetry_reader IDENTIFIED WITH sha256_password BY {reader:String};
ALTER USER telemetry_reader IDENTIFIED WITH sha256_password BY {reader:String};
GRANT telemetry_db_lord TO telemetry_reader;
-- All db_lord queries together; leaves memory for dashboards, receipts and inserts.
CREATE SETTINGS PROFILE OR REPLACE telemetry_db_lord_limits
SETTINGS max_memory_usage_for_user = 4294967296 CONST
TO telemetry_reader;

CREATE USER IF NOT EXISTS telemetry_verifier IDENTIFIED WITH sha256_password BY {receipt:String};
ALTER USER telemetry_verifier IDENTIFIED WITH sha256_password BY {receipt:String};
GRANT telemetry_receipt TO telemetry_verifier;
