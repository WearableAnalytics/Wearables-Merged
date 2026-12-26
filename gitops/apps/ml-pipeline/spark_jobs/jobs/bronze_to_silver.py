"""
Structured Streaming: Delta Bronze -> Delta Silver (via LakeFS)
Parses raw line-protocol payloads into structured columns.
"""
import os
from pyspark.sql import SparkSession
from pyspark.sql.functions import (
    array, array_compact, coalesce, col, current_timestamp, expr, lit, nullif, regexp_extract, regexp_replace, size,
    split, struct, to_date, when,
)

# --- Config from environment ---
S3_ENDPOINT = os.environ["S3_ENDPOINT"]
S3_ACCESS_KEY = os.environ["S3_ACCESS_KEY"]
S3_SECRET_KEY = os.environ["S3_SECRET_KEY"]
BRONZE_BUCKET = os.environ.get("BRONZE_BUCKET", "lake-bronze")
BRONZE_PATH = f"s3a://{BRONZE_BUCKET}/bronze_datalake"

LAKEFS_ENDPOINT = os.environ["LAKEFS_ENDPOINT"]
LAKEFS_ACCESS_KEY = os.environ["LAKEFS_ACCESS_KEY"]
LAKEFS_SECRET_KEY = os.environ["LAKEFS_SECRET_KEY"]

SILVER_LAKEFS_REPO = os.environ.get("SILVER_LAKEFS_REPO", "lake-silver")
SILVER_LAKEFS_BRANCH = os.environ.get("SILVER_LAKEFS_BRANCH", "processed")
SILVER_PATH = f"s3a://{SILVER_LAKEFS_REPO}/{SILVER_LAKEFS_BRANCH}/silver_datalake"
SILVER_CHECKPOINT_PATH = f"s3a://{SILVER_LAKEFS_REPO}/{SILVER_LAKEFS_BRANCH}/_checkpoints/structured_streaming_bronze_to_silver"
QUARANTINE_PATH = f"s3a://{SILVER_LAKEFS_REPO}/{SILVER_LAKEFS_BRANCH}/silver_quarantine"
QUARANTINE_CHECKPOINT_PATH = f"s3a://{SILVER_LAKEFS_REPO}/{SILVER_LAKEFS_BRANCH}/_checkpoints/structured_streaming_bronze_to_quarantine"

# --- Plausibility: readings that cannot be real go to quarantine, not to silver ---
# A heart rate outside this range (bpm) is a sensor artefact (loose watch, no skin contact). Gold's resting_hr is the
# lowest hourly mean during sleep, so a single such reading would become the night's resting heart rate.
HEART_RATE_MIN, HEART_RATE_MAX = 25, 220
# A reading more than this ahead of the processing time comes from a device with a wrong clock. Up to it is accepted:
# clocks drift and time zones get mixed up, but not by a day.
MAX_FUTURE = "INTERVAL 1 DAY"

# --- Spark Session ---
spark = SparkSession.builder \
    .appName("BRONZE_TO_SILVER_STREAM") \
    .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension") \
    .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog") \
    .config("spark.delta.logStore.class", "org.apache.spark.sql.delta.storage.S3SingleDriverLogStore") \
    .getOrCreate()

# --- S3A config: per-bucket credentials (Bronze=SeaweedFS, Silver=LakeFS) ---
per_bucket_settings = {
    f"fs.s3a.bucket.{BRONZE_BUCKET}.endpoint": S3_ENDPOINT,
    f"fs.s3a.bucket.{BRONZE_BUCKET}.access.key": S3_ACCESS_KEY,
    f"fs.s3a.bucket.{BRONZE_BUCKET}.secret.key": S3_SECRET_KEY,
    f"fs.s3a.bucket.{SILVER_LAKEFS_REPO}.endpoint": LAKEFS_ENDPOINT,
    f"fs.s3a.bucket.{SILVER_LAKEFS_REPO}.access.key": LAKEFS_ACCESS_KEY,
    f"fs.s3a.bucket.{SILVER_LAKEFS_REPO}.secret.key": LAKEFS_SECRET_KEY,
}
global_settings = {
    "fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
    "fs.s3a.path.style.access": "true",
    "fs.s3a.connection.ssl.enabled": "false",
    "fs.s3a.endpoint.region": "us-east-1",
}

hadoop_conf = spark.sparkContext._jsc.hadoopConfiguration()
for k, v in {**global_settings, **per_bucket_settings}.items():
    spark.conf.set(f"spark.hadoop.{k}", v)
    hadoop_conf.set(k, v)

# --- Read Bronze, transform to Silver ---
bronze_stream = spark.readStream.format("delta").load(BRONZE_PATH)

parsed_df = (
    bronze_stream
    .withColumn("header_part", regexp_extract(col("raw_payload"), r"^((?:[^ \\]|\\.)+) ", 1))
    .withColumn("value", regexp_extract(col("raw_payload"), r"[ ,]value=(-?[\d.]+(?:[eE][-+]?\d+)?)", 1).try_cast("double"))
    .withColumn("raw_ts", regexp_extract(col("raw_payload"), r" (\d+)$", 1).try_cast("long"))
    .withColumn("device_id", regexp_replace(regexp_extract(
        col("header_part"), r"(?:^|,)device-id-reference=Patient/((?:[^,\s\\]|\\.)+)", 1), r"\\(.)", "$1"))
    .withColumn("measurement", split(col("header_part"), ",").getItem(0))
    .withColumn("tags", struct(
        regexp_extract(col("header_part"), r"category=([^, ]+)", 1).alias("category"),
        regexp_extract(col("header_part"), r"version=([^, ]+)", 1).alias("version"),
    ))
    .withColumn("event_time", (col("raw_ts") / 1_000_000_000).cast("timestamp"))
    .withColumn("event_date", to_date(col("event_time")))
    # Added for gold. The measurement kind is already in tags.category (instantaneous, cumulative or duration).
    # Cumulative and duration readings carry their period in the string fields period_start / period_end (UTC).
    .withColumn("value_unit", nullif(regexp_replace(regexp_extract(
        col("header_part"), r"(?:^|,)valueUnit=((?:[^,\s\\]|\\.)+)", 1), r"\\(.)", "$1"), lit("")))
    .withColumn("period_start", regexp_extract(
        col("raw_payload"), r'[ ,]period_start="((?:[^"\\]|\\.)*)"', 1).try_cast("timestamp"))
    .withColumn("period_end", regexp_extract(
        col("raw_payload"), r'[ ,]period_end="((?:[^"\\]|\\.)*)"', 1).try_cast("timestamp"))
    .withColumn("source_platform", nullif(regexp_replace(regexp_extract(
        col("raw_payload"), r'[ ,]source_platform="((?:[^"\\]|\\.)*)"', 1), r"\\(.)", "$1"), lit("")))
    # The device that measured the reading (e.g. iphone, apple-watch); gold_hourly splits phone and watch channels by it.
    .withColumn("source_device_id", nullif(regexp_replace(regexp_extract(
        col("raw_payload"), r'[ ,]source_device_id="((?:[^"\\]|\\.)*)"', 1), r"\\(.)", "$1"), lit("")))
    # Why a row is rejected; empty means it goes to silver, otherwise to quarantine.
    .withColumn("reasons", array_compact(array(
        when(coalesce(col("device_id"), lit("")) == "", lit("missing_patient_id")),
        when(col("value").isNull(), lit("missing_value")),
        when(col("event_time").isNull(), lit("missing_timestamp")),
        when(coalesce(col("measurement"), lit("")) == "", lit("missing_measurement")),
        when((col("measurement") == "heart-rate") & ~col("value").between(HEART_RATE_MIN, HEART_RATE_MAX),
             lit("implausible_heart_rate")),
        when((col("measurement") == "steps") & (col("value") < 0), lit("negative_steps")),
        when(col("event_time") > current_timestamp() + expr(MAX_FUTURE), lit("future_timestamp")),
    )))
)

silver_df = parsed_df.filter(size(col("reasons")) == 0).select(
    "device_id", "event_date", "measurement", "value", "event_time", "tags", "ingestion_timestamp",
    "value_unit", "period_start", "period_end", "source_platform", "source_device_id")

# Rejected rows keep the raw line and their Kafka position, so they can be traced and parsed again.
quarantine_df = parsed_df.filter(size(col("reasons")) > 0).select(
    "raw_payload", "reasons", "topic", "partition", "offset", "kafka_timestamp", "ingestion_timestamp")

# --- Write Silver and Quarantine Delta ---
silver_query = (
    silver_df.writeStream
    .format("delta")
    .outputMode("append")
    .option("checkpointLocation", SILVER_CHECKPOINT_PATH)
    .option("mergeSchema", "true")  # adds the new nullable columns to the existing silver table
    .start(SILVER_PATH)
)

quarantine_query = (
    quarantine_df.writeStream
    .format("delta")
    .outputMode("append")
    .option("checkpointLocation", QUARANTINE_CHECKPOINT_PATH)
    .start(QUARANTINE_PATH)
)

spark.streams.awaitAnyTermination()
