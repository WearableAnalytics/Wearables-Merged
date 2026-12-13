"""
Structured Streaming: Kafka -> Delta Bronze Layer (SeaweedFS S3)
Reads raw wearables data from Kafka and lands it as a Delta table.
"""
import os
from pyspark.sql import SparkSession
from pyspark.sql.functions import col, current_timestamp, to_date

# --- Config from environment ---
S3_ENDPOINT = os.environ["S3_ENDPOINT"]
S3_ACCESS_KEY = os.environ["S3_ACCESS_KEY"]
S3_SECRET_KEY = os.environ["S3_SECRET_KEY"]
BUCKET_NAME = os.environ.get("BRONZE_BUCKET", "lake-bronze")

BRONZE_PATH = f"s3a://{BUCKET_NAME}/bronze_datalake"

LAKEFS_ENDPOINT = os.environ["LAKEFS_ENDPOINT"]
LAKEFS_ACCESS_KEY = os.environ["LAKEFS_ACCESS_KEY"]
LAKEFS_SECRET_KEY = os.environ["LAKEFS_SECRET_KEY"]
CHECKPOINT_LAKEFS_REPO = os.environ.get("SILVER_LAKEFS_REPO", "lake-silver")
CHECKPOINT_LAKEFS_BRANCH = os.environ.get("BRONZE_CHECKPOINT_BRANCH", "bronze-checkpoint-branch")
# Checkpoint on LakeFS. Not on the pod's disk: it is lost on every pod restart, and the job then rereads Kafka from
# the start. Not on SeaweedFS directly: SeaweedFS answers a folder path as if it were a file, so Spark cannot create
# the checkpoint there (ParentNotDirectoryException).
CHECKPOINT_PATH = f"s3a://{CHECKPOINT_LAKEFS_REPO}/{CHECKPOINT_LAKEFS_BRANCH}/_checkpoints/kafka_lp_to_bronze"

KAFKA_BOOTSTRAP_SERVERS = os.environ.get(
    "KAFKA_BOOTSTRAP_SERVERS",
    "kafka-kafka-bootstrap.kafka.svc.cluster.local:9092",
)
KAFKA_TOPIC = os.environ.get("KAFKA_TOPIC", "wearables-lp")

# --- Spark Session ---
spark = SparkSession.builder \
    .appName("RAW_TO_BRONZE_STREAM") \
    .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension") \
    .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog") \
    .config("spark.delta.logStore.class", "org.apache.spark.sql.delta.storage.S3SingleDriverLogStore") \
    .config("spark.jars.ivy", "/tmp/.ivy2") \
    .getOrCreate()


# --- S3A / Hadoop config ---
s3a_settings = {
    "fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
    "fs.s3a.endpoint": S3_ENDPOINT,
    "fs.s3a.access.key": S3_ACCESS_KEY,
    "fs.s3a.secret.key": S3_SECRET_KEY,
    "fs.s3a.path.style.access": "true",
    "fs.s3a.connection.ssl.enabled": "false",
    "fs.s3a.endpoint.region": "us-east-1",
    # The checkpoint bucket goes to LakeFS; bronze data stays on SeaweedFS.
    f"fs.s3a.bucket.{CHECKPOINT_LAKEFS_REPO}.endpoint": LAKEFS_ENDPOINT,
    f"fs.s3a.bucket.{CHECKPOINT_LAKEFS_REPO}.access.key": LAKEFS_ACCESS_KEY,
    f"fs.s3a.bucket.{CHECKPOINT_LAKEFS_REPO}.secret.key": LAKEFS_SECRET_KEY,
}

hadoop_conf = spark.sparkContext._jsc.hadoopConfiguration()
for k, v in s3a_settings.items():
    spark.conf.set(f"spark.hadoop.{k}", v)
    hadoop_conf.set(k, v)

# --- Read from Kafka ---
raw_stream = (
    spark.readStream
    .format("kafka")
    .option("kafka.bootstrap.servers", KAFKA_BOOTSTRAP_SERVERS)
    .option("subscribe", KAFKA_TOPIC)
    .option("startingOffsets", "earliest")
    .load()
)

bronze_df = raw_stream.select(
    col("key").cast("binary"),
    col("value").cast("string").alias("raw_payload"),
    col("topic"),
    col("partition"),
    col("offset"),
    col("timestamp").alias("kafka_timestamp"),
    current_timestamp().alias("ingestion_timestamp"),
    to_date(current_timestamp()).alias("ingestion_date"),
)

# --- Write to Delta ---
query = (
    bronze_df.writeStream
    .format("delta")
    .outputMode("append")
    .option("checkpointLocation", CHECKPOINT_PATH)
    .option("path", BRONZE_PATH)
    .option("mergeSchema", "true")
    .start()
)

query.awaitTermination()
