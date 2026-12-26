"""
Batch: Delta Gold (lake-gold, branch main) -> the vitals serving tables in PostgreSQL that the LLM worker reads
(services/analytics/llm-worker/llm_worker/sql/schema.sql, database llm_serving). This is the pipeline's only
interface to the worker: it writes rows, the worker owns the tables and creates them (its migrate job).

Started by the gold-nightly CronWorkflow after gold succeeded and was merged into main. Gold is a full
recompute, so every run replaces all vitals rows in one transaction: the batch is recorded as staged, the old rows
are deleted, the new ones copied in and the batch marked committed. A reader sees the old data or the new data, never
a mix; older sync_batches rows stay as a history. sync_batches.source = the lakeFS commit of gold that was read.

v1 sends only names the worker's catalog (llm_worker/vitals/catalog.yaml, version 1) already knows: its reader stops
on a metric it does not know. The psychiatry features stay in gold until the catalog has them.

gold_daily -> vitals (all with source_key "watch": gold_daily uses watch steps only)
  patients       one row per patient_id (the db_lord patient id; importservice puts it in silver's device_id). Rows
                 whose patient_id is not a UUID are skipped: the worker addresses patients by UUID only. timezone =
                 GOLD_TIMEZONE (the zone gold's local days use, default Europe/Berlin). last_complete_night = the
                 patient's latest gold day: gold holds complete days only (silver_to_gold.py)
  sources        one watch per patient; platform = the most frequent source_platform, else "unknown"
  source_offers  steps (series, context any) if the patient ever has steps_total; hr (series, context any) if the
                 patient ever has resting_hr. A metric with no offer is "not evaluable" for the worker
  episodes       sleep: the main sleep episode, bedtime..wake_time (hours from local midnight of the day), inferred
  daily_values   steps = steps_total, rhr = resting_hr (the catalog's rhr: 10th percentile of the heart rate in the
                 main sleep), kind series, one row per gold day of an offered metric (value NULL = offered but
                 missing that day). coverage, 0-1, also on days without a value: steps = wear_hours / 24 (the worker
                 treats a value below 0.6, under ~14.5 worn hours, as missing), rhr = resting_hr_coverage (share of
                 the main sleep's hours with heart rate; 0 without one). Baseline: the values of the 28 days
                 D-28..D-1, at least MIN_BASELINE_DAYS of them: median, scale = max(1.4826 * MAD, the catalog's
                 min_scale), z
  series_5min    not sent: gold has no 5-minute buckets
"""
import json
import math
import os
import urllib.request
from base64 import b64encode
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from uuid import UUID
from zoneinfo import ZoneInfo

CATALOG_VERSION = 1
# metric -> (gold_daily column, series it is computed from, min_scale, coverage(gold row));
# min_scale as in the worker's catalog.yaml
METRICS = {
    "steps": ("steps_total", "steps", 1500.0, lambda r: min((_number(r.get("wear_hours")) or 0.0) / 24, 1.0)),
    "rhr": ("resting_hr", "hr", 2.0, lambda r: _number(r.get("resting_hr_coverage")) or 0.0),
}
SOURCE_KEY = "watch"
BASELINE_DAYS = 28
MIN_BASELINE_DAYS = 14
MAD_SCALE = 1.4826
# Refuse a batch that drops this share (or more) of the patients now in the vitals tables. Every run replaces all rows,
# so a broken gold with 3 of 50 patients would otherwise remove the other 47, and the worker would report them as
# "no data for this patient yet", which looks like a quiet patient, not a broken pipeline. Patients leaving a study one
# by one stay far below it. For an intended large drop (a study ends) set VITALS_ALLOW_PATIENT_DROP=true for one run.
MAX_MISSING_SHARE = 0.8
GOLD_COLUMNS = ["patient_id", "day", "source_platform", "wear_hours", "steps_total", "resting_hr", "resting_hr_coverage",
                "bedtime", "wake_time"]

# Children first: the order rows are deleted in. Inserted in the reverse order.
TABLES = {
    "vitals.daily_values": ["patient_id", "metric", "day", "value", "n", "coverage", "kind", "source_key",
                            "baseline_median", "baseline_scale", "baseline_n", "z"],
    "vitals.episodes": ["patient_id", "kind", "start_at", "end_at", "source_key", "inferred"],
    "vitals.source_offers": ["patient_id", "source_key", "name", "kind", "context", "median_interval_s"],
    "vitals.sources": ["patient_id", "source_key", "platform", "device_class", "label", "first_seen", "last_seen"],
    "vitals.patients": ["patient_id", "timezone", "last_complete_night", "last_data_at"],
}
CLEARED = ["vitals.series_5min", *TABLES]


@dataclass
class VitalsRows:
    """Rows per vitals table, columns as in TABLES (batch_id is added when writing)."""
    covers_from: date | None = None
    covers_to: date | None = None
    skipped_patients: int = 0  # patient_id not a UUID
    tables: dict[str, list[tuple]] = field(default_factory=lambda: {t: [] for t in TABLES})


def _number(v) -> float | None:
    """A gold value as a float; None for null / NaN (pandas turns null doubles into NaN)."""
    if v is None:
        return None
    v = float(v)
    return None if math.isnan(v) else v


def _baseline(history: list[tuple[date, float | None]], day: date, min_scale: float):
    """(median, scale, n) over the values of D-28..D-1; (None, None, n) with fewer than MIN_BASELINE_DAYS."""
    start = day - timedelta(days=BASELINE_DAYS)
    values = [v for d, v in history if start <= d < day and v is not None]
    if len(values) < MIN_BASELINE_DAYS:
        return None, None, len(values)
    mid = median(values)
    mad = median(abs(v - mid) for v in values)
    return mid, max(MAD_SCALE * mad, min_scale), len(values)


def _at(day: date, hours: float, zone: ZoneInfo) -> datetime:
    """Local midnight of day plus elapsed hours (as gold counts them), in UTC."""
    return datetime.combine(day, time(), zone).astimezone(timezone.utc) + timedelta(hours=hours)


def _is_uuid(value) -> bool:
    try:
        UUID(str(value))
        return True
    except ValueError:
        return False


def vitals_rows(gold: list[dict], time_zone: str = "Europe/Berlin") -> VitalsRows:
    """gold_daily rows (dicts with GOLD_COLUMNS) -> the vitals rows. Pure: no Spark, no database."""
    zone = ZoneInfo(time_zone)
    out = VitalsRows()
    by_patient: dict[str, list[dict]] = {}
    for r in gold:
        by_patient.setdefault(r["patient_id"], []).append(r)
    unusable = [pid for pid in by_patient if not _is_uuid(pid)]
    out.skipped_patients = len(unusable)
    for pid in unusable:
        del by_patient[pid]
    gold = [r for rows in by_patient.values() for r in rows]
    days = [r["day"] for r in gold]
    out.covers_from, out.covers_to = (min(days), max(days)) if days else (None, None)
    t = out.tables

    for pid in sorted(by_patient):
        rows = sorted(by_patient[pid], key=lambda r: r["day"])
        first, last = rows[0]["day"], rows[-1]["day"]
        t["vitals.patients"].append((pid, time_zone, last, None))  # gold has complete days only

        platforms = Counter(r["source_platform"] for r in rows if r.get("source_platform"))
        platform = platforms.most_common(1)[0][0] if platforms else "unknown"
        t["vitals.sources"].append((pid, SOURCE_KEY, platform, "watch", "Watch", first, last))

        for metric, (column, series, min_scale, coverage) in METRICS.items():
            history = [(r["day"], _number(r.get(column))) for r in rows]
            if all(v is None for _, v in history):
                continue  # never delivered: not offered, so not evaluable
            t["vitals.source_offers"].append((pid, SOURCE_KEY, series, "series", "any", None))
            for r, (day, value) in zip(rows, history):
                mid, scale, n = _baseline(history, day, min_scale)
                z = None if value is None or mid is None else (value - mid) / scale
                t["vitals.daily_values"].append((pid, metric, day, value, None, coverage(r),
                                                 "series", SOURCE_KEY, mid, scale, n, z))

        for r in rows:
            bed, wake = _number(r.get("bedtime")), _number(r.get("wake_time"))
            if bed is not None and wake is not None and wake > bed:
                t["vitals.episodes"].append(
                    (pid, "sleep", _at(r["day"], bed, zone), _at(r["day"], wake, zone), SOURCE_KEY, True))
    return out


def check_patient_drop(previous: set[str], new: set[str]) -> None:
    """Raise when the new batch would remove MAX_MISSING_SHARE or more of the previous patients."""
    if not previous:
        return  # the first batch
    missing = previous - new
    if len(missing) / len(previous) >= MAX_MISSING_SHARE:
        raise ValueError(
            f"{len(missing)} of the {len(previous)} patients in the vitals tables are not in this gold "
            f"({len(new)} patients): not replacing the vitals tables. If the drop is intended, run once with "
            f"VITALS_ALLOW_PATIENT_DROP=true")


def write_batch(conn, rows: VitalsRows, batch_id: str, source: str, allow_patient_drop: bool = False) -> None:
    """Replace all vitals rows with these, as one committed batch (psycopg 3 connection)."""
    if rows.covers_from is None:
        raise ValueError("gold_daily is empty: not replacing the vitals tables with nothing")
    with conn.transaction():
        if not allow_patient_drop:
            previous = {pid for (pid,) in conn.execute("SELECT patient_id FROM vitals.patients")}
            check_patient_drop(previous, {r[0] for r in rows.tables["vitals.patients"]})
        conn.execute(
            "INSERT INTO vitals.sync_batches (batch_id, catalog_version, source, covers_from, covers_to, status)"
            " VALUES (%s, %s, %s, %s, %s, 'staged')",
            (batch_id, CATALOG_VERSION, source, rows.covers_from, rows.covers_to),
        )
        for table in CLEARED:  # DELETE, not TRUNCATE: readers keep seeing the old rows until the commit
            conn.execute(f"DELETE FROM {table}")
        for table in reversed(TABLES):
            columns = [*TABLES[table], "batch_id"]
            with conn.cursor() as cur, cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
                for row in rows.tables[table]:
                    copy.write_row((*row, batch_id))
        conn.execute(
            "UPDATE vitals.sync_batches SET status = 'committed', committed_at = now() WHERE batch_id = %s",
            (batch_id,),
        )


def lakefs_commit(endpoint: str, access_key: str, secret_key: str, repo: str, branch: str) -> str:
    """The commit id the branch points to (lakeFS REST API)."""
    request = urllib.request.Request(f"{endpoint.rstrip('/')}/api/v1/repositories/{repo}/branches/{branch}")
    token = b64encode(f"{access_key}:{secret_key}".encode()).decode()
    request.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["commit_id"]


def main() -> None:
    import psycopg
    from pyspark.sql import SparkSession

    lakefs_endpoint = os.environ["LAKEFS_ENDPOINT"]
    lakefs_access_key = os.environ["LAKEFS_ACCESS_KEY"]
    lakefs_secret_key = os.environ["LAKEFS_SECRET_KEY"]
    gold_repo = os.environ.get("GOLD_LAKEFS_REPO", "lake-gold")
    gold_branch = os.environ.get("VITALS_READ_BRANCH", "main")
    time_zone = os.environ.get("GOLD_TIMEZONE", "Europe/Berlin")
    dsn = os.environ["VITALS_DSN"]  # without the password, which is the Shared Value in VITALS_DB_PASSWORD
    password = os.environ["VITALS_DB_PASSWORD"]
    allow_patient_drop = os.environ.get("VITALS_ALLOW_PATIENT_DROP", "").lower() == "true"

    # Pin the commit first and read that commit, so the rows and sync_batches.source always agree.
    commit = lakefs_commit(lakefs_endpoint, lakefs_access_key, lakefs_secret_key, gold_repo, gold_branch)

    spark = SparkSession.builder \
        .appName("GOLD_TO_VITALS_BATCH") \
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension") \
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog") \
        .config("spark.delta.logStore.class", "org.apache.spark.sql.delta.storage.S3SingleDriverLogStore") \
        .config("spark.sql.session.timeZone", time_zone) \
        .getOrCreate()
    settings = {
        "fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
        "fs.s3a.path.style.access": "true",
        "fs.s3a.connection.ssl.enabled": "false",
        "fs.s3a.endpoint.region": "us-east-1",
        f"fs.s3a.bucket.{gold_repo}.endpoint": lakefs_endpoint,
        f"fs.s3a.bucket.{gold_repo}.access.key": lakefs_access_key,
        f"fs.s3a.bucket.{gold_repo}.secret.key": lakefs_secret_key,
    }
    hadoop_conf = spark.sparkContext._jsc.hadoopConfiguration()
    for k, v in settings.items():
        spark.conf.set(f"spark.hadoop.{k}", v)
        hadoop_conf.set(k, v)

    gold = [r.asDict() for r in spark.read.format("delta").load(f"s3a://{gold_repo}/{commit}/gold_daily")
            .select(*GOLD_COLUMNS).collect()]
    spark.stop()

    rows = vitals_rows(gold, time_zone)
    batch_id = f"gold-{commit[:12]}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    with psycopg.connect(dsn, password=password) as conn:
        write_batch(conn, rows, batch_id, f"lakefs://{gold_repo}@{commit}", allow_patient_drop)
    print(f"vitals batch {batch_id}: " + ", ".join(f"{t} {len(r)}" for t, r in rows.tables.items())
          + f"; skipped {rows.skipped_patients} patient ids that are not UUIDs")


if __name__ == "__main__":
    main()
