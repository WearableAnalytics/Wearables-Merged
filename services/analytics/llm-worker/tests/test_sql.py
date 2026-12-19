"""`migrate` creates every schema from the files in llm_worker/sql, in order, and can run again."""

import re

import pytest

from llm_worker.sql import migrate, sql_files

pytestmark = pytest.mark.integration

SCHEMAS = {"tasks", "scheduler", "vitals", "patient_context"}


def test_sql_files_run_in_name_order():
    assert [f.name for f in sql_files()] == [
        "00_tasks.sql",
        "10_scheduler.sql",
        "20_vitals.sql",
        "30_patient_context.sql",
    ]


def test_migrate_creates_the_schemas_and_can_run_again(conn):
    migrate(conn)  # the fixture already ran it once

    schemas = {r[0] for r in conn.execute("SELECT schema_name FROM information_schema.schemata").fetchall()}
    assert schemas >= SCHEMAS


@pytest.mark.parametrize(
    ("column", "values"),
    [
        ("trigger", {"chat", "schedule"}),
        ("state", {"pending", "processing", "finished", "failed", "superseded", "expired"}),
    ],
)
def test_task_runs_checks(conn, column, values):
    definition = conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", (f"task_runs_{column}_check",)
    ).fetchone()[0]
    assert set(re.findall(r"'(\w+)'", definition)) == values


V2_TABLES = {"sync_batches", "patients", "sources", "source_offers", "episodes", "series_5min", "daily_values"}


def test_vitals_has_the_v2_tables_only(conn):
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'vitals'"
        ).fetchall()
    }
    assert tables == V2_TABLES


def test_migrate_drops_the_v1_serving_tables(conn):
    conn.execute("DROP SCHEMA vitals CASCADE")
    conn.execute("CREATE SCHEMA vitals")
    conn.execute(
        "CREATE TABLE vitals.sync_batches (batch_id text PRIMARY KEY, night_from date, night_to date, status text)"
    )
    conn.execute("CREATE TABLE vitals.nightly_features (patient_id text, night_date date)")
    conn.execute("CREATE SCHEMA vitals_staging")

    migrate(conn)

    tables = {
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'vitals'"
        ).fetchall()
    }
    assert tables == V2_TABLES
    assert (
        conn.execute(
            "SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'vitals_staging'"
        ).fetchone()[0]
        == 0
    )


def _batch(conn):
    conn.execute(
        "INSERT INTO vitals.sync_batches (batch_id, catalog_version, source, covers_from, covers_to, status)"
        " VALUES ('b', 1, 'test', '2026-03-01', '2026-03-14', 'committed')"
    )


@pytest.mark.parametrize(
    "bucket_start",
    ["2026-03-14 01:02:00+00", "2026-03-14 01:00:30+00"],
    ids=["minute", "second"],
)
def test_series_buckets_are_aligned_to_five_minutes(conn, bucket_start):
    _batch(conn)
    with pytest.raises(Exception, match="bucket"):
        conn.execute(
            "INSERT INTO vitals.series_5min"
            " (patient_id, signal, bucket_start, mean, min, max, n, covered_s, context, source_key, batch_id)"
            " VALUES ('p', 'hr', %s, 60, 60, 60, 1, 300, 'sleep', 's', 'b')",
            (bucket_start,),
        )


def test_daily_values_coverage_is_a_fraction(conn):
    _batch(conn)
    with pytest.raises(Exception, match="coverage"):
        conn.execute(
            "INSERT INTO vitals.daily_values (patient_id, metric, day, value, coverage, kind, source_key, batch_id)"
            " VALUES ('p', 'rhr', '2026-03-14', 60, 1.5, 'series', 's', 'b')"
        )


def test_rule_versions_are_append_only(conn):
    conn.execute("INSERT INTO scheduler.cohorts (name, owner) VALUES ('c', 'd')")
    conn.execute("INSERT INTO scheduler.rules (name, owner, cohort_id) VALUES ('r', 'd', 1)")
    conn.execute("INSERT INTO scheduler.rule_versions (rule_id, version, spec, created_by) VALUES (1, 1, '{}', 'd')")

    with pytest.raises(Exception, match="append-only"):
        conn.execute("UPDATE scheduler.rule_versions SET created_by = 'x'")
