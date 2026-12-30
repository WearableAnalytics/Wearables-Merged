"""The new silver columns of jobs/bronze_to_silver.py, on synthetic line-protocol rows.

The job file runs unchanged: its S3 paths are redirected to temporary folders and its streams run once.
"""
import runpy
import time
from datetime import datetime

import pytest

from conftest import JOBS

T10 = 1767261600 * 10**9  # 2026-01-01T10:00:00Z in ns
OLD_COLUMNS = ["device_id", "event_date", "measurement", "value", "event_time", "tags", "ingestion_timestamp"]


@pytest.fixture
def run_job(spark, tmp_path, monkeypatch):
    from pyspark.sql.streaming import DataStreamReader, DataStreamWriter

    for key in ("S3_ENDPOINT", "S3_ACCESS_KEY", "S3_SECRET_KEY", "LAKEFS_ENDPOINT", "LAKEFS_ACCESS_KEY", "LAKEFS_SECRET_KEY"):
        monkeypatch.setenv(key, "unused")
    local = lambda path: str(tmp_path / path.replace("s3a://", "").replace("/", "_"))  # noqa: E731
    load, option, start = DataStreamReader.load, DataStreamWriter.option, DataStreamWriter.start
    monkeypatch.setattr(DataStreamReader, "load", lambda self, path=None, **kw: load(self, local(path)))
    monkeypatch.setattr(DataStreamWriter, "option",
                        lambda self, k, v: option(self, k, local(v) if k == "checkpointLocation" else v))
    monkeypatch.setattr(DataStreamWriter, "start",
                        lambda self, path=None, **kw: start(self.trigger(availableNow=True), local(path)))

    def run(*lines, existing_silver=None):
        bronze = spark.createDataFrame(
            [(line, "wearables-lp", 0, i, datetime(2026, 1, 3), datetime(2026, 1, 3)) for i, line in enumerate(lines)],
            "raw_payload string, topic string, partition int, offset long, kafka_timestamp timestamp, "
            "ingestion_timestamp timestamp")
        bronze.write.format("delta").save(local("s3a://lake-bronze/bronze_datalake"))
        silver_path = local("s3a://lake-silver/processed/silver_datalake")
        if existing_silver is not None:
            existing_silver.write.format("delta").save(silver_path)
        try:
            runpy.run_path(str(JOBS / "bronze_to_silver.py"), run_name="__main__")
        finally:
            for query in spark.streams.active:
                query.awaitTermination()
        return spark.read.format("delta").load(silver_path)

    run.quarantine = lambda: spark.read.format("delta").load(local("s3a://lake-silver/processed/silver_quarantine"))
    return run


def test_new_fields_of_each_kind(run_job):
    silver = run_job(
        "heart-rate,device-id-reference=Patient/p1,valueUnit=/min,category=instantaneous "
        f'value=61.5,source_platform="apple-health",source_device_id="Apple Watch" {T10}',
        "steps,valueUnit=1,category=cumulative,device-id-reference=Patient/p1 "
        f'period_end="2026-01-01T11:00:00Z",value=420,period_start="2026-01-01T10:00:00Z" {T10}',
        "sleep-asleep,category=duration,device-id-reference=Patient/p1,valueUnit=min "
        f'period_start="2026-01-01T23:10:00Z",value=95,period_end="2026-01-02T00:45:00.123456789Z" {T10}',
    )
    rows = {r.measurement: r for r in silver.collect()}
    hr, steps, sleep = rows["heart-rate"], rows["steps"], rows["sleep-asleep"]
    assert (hr.tags.category, hr.value_unit, hr.source_platform) == ("instantaneous", "/min", "apple-health")
    assert hr.period_start is None and hr.period_end is None
    assert (hr.source_device_id, steps.source_device_id) == ("Apple Watch", None)
    assert (steps.tags.category, steps.value_unit, steps.source_platform) == ("cumulative", "1", None)
    assert (steps.period_start, steps.period_end) == (datetime(2026, 1, 1, 10), datetime(2026, 1, 1, 11))
    assert (sleep.tags.category, sleep.value_unit) == ("duration", "min")
    assert sleep.period_start == datetime(2026, 1, 1, 23, 10)
    assert sleep.period_end.replace(microsecond=0) == datetime(2026, 1, 2, 0, 45)  # across midnight, ns cut to µs


def test_escaped_values_are_unescaped(run_job):
    silver = run_job(
        r"steps,device-id-reference=Patient/p1,valueUnit=a\ b\,c "
        r'source_name="x y",source_platform="say \"hi\" \\ there",value=1 ' + str(T10))
    [row] = silver.collect()
    assert row.value_unit == "a b,c"
    assert row.source_platform == r'say "hi" \ there'


def test_new_columns_merge_into_existing_silver(spark, run_job):
    old = spark.createDataFrame([("p0", datetime(2025, 1, 1).date(), "steps", 1.0, datetime(2025, 1, 1), ("", ""),
                                  datetime(2025, 1, 2))],
                                "device_id string, event_date date, measurement string, value double, "
                                "event_time timestamp, tags struct<category:string,version:string>, "
                                "ingestion_timestamp timestamp")
    silver = run_job(f"steps,device-id-reference=Patient/p1 value=5 {T10}", existing_silver=old)
    assert silver.columns == OLD_COLUMNS + ["value_unit", "period_start", "period_end", "source_platform",
                                            "source_device_id"]
    rows = {r.device_id: r for r in silver.collect()}
    assert rows["p0"].value_unit is None and rows["p0"].period_end is None  # the old row keeps working
    assert rows["p1"].value == 5.0 and rows["p1"].source_platform is None  # missing fields are null


def test_impossible_values_go_to_quarantine(run_job):
    now = time.time_ns()
    hour, day = 3600 * 10**9, 24 * 3600 * 10**9

    def hr(value, ts=T10):
        return f"heart-rate,device-id-reference=Patient/p1,category=instantaneous value={value} {ts}"

    def steps(value):
        return f"steps,device-id-reference=Patient/p1,category=cumulative value={value} {T10}"

    silver = run_job(
        hr(0), hr(250), hr(24.9), hr(220.1),        # outside 25-220 bpm
        hr(25), hr(220), hr(61),                    # the limits themselves are kept
        steps(-5), steps(0), steps(420),            # negative steps out, zero kept
        hr(70, now + 2 * day), hr(71, now + hour),  # more than a day ahead out; an hour of clock drift kept
    )
    kept = sorted((r.measurement, r.value) for r in silver.collect())
    assert kept == [("heart-rate", 25.0), ("heart-rate", 61.0), ("heart-rate", 71.0), ("heart-rate", 220.0),
                    ("steps", 0.0), ("steps", 420.0)]
    reasons = sorted(r for row in run_job.quarantine().collect() for r in row.reasons)
    assert reasons == ["future_timestamp"] + ["implausible_heart_rate"] * 4 + ["negative_steps"]
