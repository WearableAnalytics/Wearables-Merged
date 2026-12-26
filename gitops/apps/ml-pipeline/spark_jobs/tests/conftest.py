"""A local SparkSession with Delta for the job tests (no S3, no cluster). Tests use synthetic rows only.

Needs Java 17+; the versions match spark_jobs/Dockerfile:
  uv run --no-project --python 3.11 --with pyspark==4.1.1 --with delta-spark==4.1.0 --with pytest --with pyyaml \
    python -m pytest gitops/apps/ml-pipeline/spark_jobs/tests
"""
import os
import sys
import time
from pathlib import Path

import pytest

JOBS = Path(__file__).resolve().parents[1] / "jobs"
sys.path.insert(0, str(JOBS))

# PySpark returns timestamps in the local time zone; pin it to UTC like the Spark session.
os.environ["TZ"] = "UTC"
time.tzset()


@pytest.fixture(scope="session")
def spark():
    pyspark = pytest.importorskip("pyspark")
    delta = pytest.importorskip("delta")
    builder = (
        pyspark.sql.SparkSession.builder.master("local[2]")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.driver.memory", "3g")  # 1g, later 2g, ran out over the whole suite (not in a single test)
        .config("spark.ui.enabled", "false")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
    )
    session = delta.configure_spark_with_delta_pip(builder).getOrCreate()
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()
