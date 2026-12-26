"""gold_to_vitals: the mapping from gold_daily rows (synthetic) to the worker's vitals tables, and the write into a
real PostgreSQL with the worker's own schema (services/analytics/llm-worker/llm_worker/sql/schema.sql).

The mapping tests need no Spark. The database tests need Docker; they are skipped without it:
  uv run --no-project --python 3.11 --with pytest --with pyyaml --with "psycopg[binary]" \
    --with "testcontainers[postgres]" python -m pytest gitops/apps/ml-pipeline/spark_jobs/tests/test_gold_to_vitals.py
"""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
import yaml

import gold_to_vitals as g

WORKER = Path(__file__).resolve().parents[5] / "services" / "analytics" / "llm-worker" / "llm_worker"
START = date(2026, 1, 1)
P1, P2 = (str(uuid5(NAMESPACE_URL, name)) for name in ("p1", "p2"))  # db_lord patient ids are UUIDs


def gold_row(pid, day, steps=None, rhr=None, bed=None, wake=None, platform="apple_health", wear=18.0, rhr_cov=1.0):
    return {"patient_id": pid, "day": day, "source_platform": platform, "wear_hours": wear, "steps_total": steps,
            "resting_hr": rhr, "resting_hr_coverage": rhr_cov, "bedtime": bed, "wake_time": wake}


def history(pid=P1, days=30, **last):
    """days rows of steady values (steps 8000 +- 500, rhr 60 +- 1), the last row overridden by last."""
    rows = [gold_row(pid, START + timedelta(days=i), steps=8000 + (500 if i % 2 else -500), rhr=60 + (i % 3 - 1),
                     bed=-1.0, wake=7.0) for i in range(days)]
    rows[-1].update({{"steps": "steps_total", "rhr": "resting_hr"}.get(k, k): v for k, v in last.items()})
    return rows


def table(rows, name):
    return [dict(zip(g.TABLES[name], r)) for r in rows.tables[name]]


def test_catalog_matches_the_worker():
    catalog = yaml.safe_load((WORKER / "vitals" / "catalog.yaml").read_text())
    assert g.CATALOG_VERSION == catalog["version"]
    for metric, (_, series, min_scale, _) in g.METRICS.items():
        assert catalog["metrics"][metric]["min_scale"] == min_scale
        assert catalog["metrics"][metric]["source_series"] == series
        assert series in catalog["series"]


def test_patient_source_and_offers():
    rows = g.vitals_rows(history(), "UTC")
    assert table(rows, "vitals.patients") == [
        {"patient_id": P1, "timezone": "UTC", "last_complete_night": START + timedelta(days=29),  # the latest day
         "last_data_at": None}]
    (source,) = table(rows, "vitals.sources")
    assert (source["platform"], source["device_class"], source["first_seen"]) == ("apple_health", "watch", START)
    assert {(o["name"], o["kind"], o["context"]) for o in table(rows, "vitals.source_offers")} == {
        ("steps", "series", "any"), ("hr", "series", "any")}
    assert (rows.covers_from, rows.covers_to) == (START, START + timedelta(days=29))


def test_a_metric_never_delivered_is_not_offered():
    rows = g.vitals_rows([gold_row(P1, START + timedelta(days=i), steps=5000) for i in range(3)])
    assert [o[2] for o in rows.tables["vitals.source_offers"]] == ["steps"]
    assert {d[1] for d in rows.tables["vitals.daily_values"]} == {"steps"}


def test_baseline_and_z():
    rows = g.vitals_rows(history(steps=2000), "UTC")
    steps = [d for d in table(rows, "vitals.daily_values") if d["metric"] == "steps"]
    assert all(d["baseline_median"] is None and d["z"] is None for d in steps[:14])  # fewer than 14 days before
    last = steps[-1]
    assert last["baseline_n"] == 28 and last["baseline_median"] == 8000
    assert last["baseline_scale"] == 1500.0  # 1.4826 * MAD 500 = 741, below the catalog's floor
    assert last["z"] == pytest.approx((2000 - 8000) / 1500)


def test_scale_is_floored_by_min_scale():
    rows = g.vitals_rows([gold_row(P1, START + timedelta(days=i), rhr=60.0) for i in range(20)])
    last = table(rows, "vitals.daily_values")[-1]
    assert (last["baseline_median"], last["baseline_scale"], last["z"]) == (60.0, 2.0, 0.0)


def test_missing_value_is_a_row_without_value():
    rows = g.vitals_rows(history(steps=float("nan")), "UTC")  # pandas-style null
    last = [d for d in table(rows, "vitals.daily_values") if d["metric"] == "steps"][-1]
    assert (last["value"], last["coverage"], last["z"]) == (None, 0.75, None)  # worn 18 h, but no steps value
    assert last["baseline_median"] == 8000  # the baseline is still known


def test_sleep_episode_in_local_time():
    rows = g.vitals_rows([gold_row(P1, date(2026, 7, 1), bed=-1.5, wake=7.25)], "Europe/Berlin")
    (ep,) = table(rows, "vitals.episodes")
    # 22:30 on 30 June to 07:15 on 1 July, Berlin summer time (UTC+2)
    assert ep["start_at"] == datetime(2026, 6, 30, 20, 30, tzinfo=timezone.utc)
    assert ep["end_at"] == datetime(2026, 7, 1, 5, 15, tzinfo=timezone.utc)
    assert (ep["kind"], ep["inferred"]) == ("sleep", True)
    assert table(rows, "vitals.patients")[0]["last_complete_night"] == date(2026, 7, 1)  # gold days are complete


def test_coverage_steps_from_worn_hours_rhr_from_gold():
    rows = g.vitals_rows([gold_row(P1, START, steps=6000, rhr=55.0, wear=12.0, rhr_cov=0.5),
                          gold_row(P1, START + timedelta(days=1), wear=6.0, rhr_cov=None)], "UTC")
    cov = {(d["metric"], d["day"]): d["coverage"] for d in table(rows, "vitals.daily_values")}
    assert cov[("steps", START)] == 0.5 and cov[("rhr", START)] == 0.5
    assert cov[("steps", START + timedelta(days=1))] == 0.25  # too little wear for a value: still the worn share
    assert cov[("rhr", START + timedelta(days=1))] == 0.0      # no main sleep


def test_patient_ids_that_are_not_uuids_are_skipped():
    rows = g.vitals_rows(history() + history("deployment-check"), "UTC")
    assert [p[0] for p in rows.tables["vitals.patients"]] == [P1] and rows.skipped_patients == 1
    assert {d[0] for d in rows.tables["vitals.daily_values"]} == {P1}


def test_empty_gold_is_refused():
    with pytest.raises(ValueError):
        g.write_batch(None, g.vitals_rows([]), "b", "s")


PATIENTS = [str(uuid5(NAMESPACE_URL, f"p{i}")) for i in range(10)]


def test_a_drop_of_80_percent_of_the_patients_is_refused():
    with pytest.raises(ValueError, match="8 of the 10 patients"):
        g.check_patient_drop(set(PATIENTS), set(PATIENTS[:2]))


def test_smaller_drops_and_new_patients_pass():
    g.check_patient_drop(set(PATIENTS), set(PATIENTS[:3]))                  # 70% gone
    g.check_patient_drop(set(PATIENTS[:2]), set(PATIENTS[:1]))              # 1 of 2 patients left a study
    g.check_patient_drop(set(), set(PATIENTS))                              # the first batch
    g.check_patient_drop(set(PATIENTS[:5]), set(PATIENTS))                  # more patients


def test_patients_replaced_by_others_count_as_missing():
    # the same number of patients, but 8 of the old ones are gone (e.g. their ids changed format)
    with pytest.raises(ValueError):
        g.check_patient_drop(set(PATIENTS[:10]), set(PATIENTS[8:]) | {str(uuid5(NAMESPACE_URL, f"n{i}")) for i in range(8)})


# --- against PostgreSQL with the worker's schema ---

@pytest.fixture(scope="module")
def conn():
    psycopg = pytest.importorskip("psycopg")
    postgres = pytest.importorskip("testcontainers.postgres")
    try:
        container = postgres.PostgresContainer("postgres:16-alpine", driver=None).start()
    except Exception as e:  # no Docker
        pytest.skip(f"no PostgreSQL container: {e}")
    with psycopg.connect(container.get_connection_url(), autocommit=True) as c:
        c.execute((WORKER / "sql" / "schema.sql").read_text())
        yield c
    container.stop()


def test_write_replaces_the_batch(conn):
    first = g.vitals_rows(history(P1) + history(P2), "UTC")
    g.write_batch(conn, first, "b1", "lakefs://lake-gold@c1")
    second = g.vitals_rows(history(P1, steps=2000), "UTC")
    g.write_batch(conn, second, "b2", "lakefs://lake-gold@c2")

    count = lambda t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    for t, rows in second.tables.items():
        assert count(t) == len(rows), t
    assert conn.execute("SELECT DISTINCT batch_id FROM vitals.daily_values").fetchall() == [("b2",)]
    assert conn.execute("SELECT batch_id, status, source FROM vitals.sync_batches ORDER BY 1").fetchall() == [
        ("b1", "committed", "lakefs://lake-gold@c1"), ("b2", "committed", "lakefs://lake-gold@c2")]


def test_a_failed_write_keeps_the_old_batch(conn):
    g.write_batch(conn, g.vitals_rows(history(P1), "UTC"), "ok", "s")
    broken = g.vitals_rows(history(P1), "UTC")
    broken.tables["vitals.daily_values"].append(broken.tables["vitals.daily_values"][0])  # duplicate key
    import psycopg

    with pytest.raises(psycopg.errors.UniqueViolation):
        g.write_batch(conn, broken, "bad", "s")
    assert conn.execute("SELECT DISTINCT batch_id FROM vitals.patients").fetchall() == [("ok",)]
    assert conn.execute("SELECT count(*) FROM vitals.sync_batches WHERE batch_id = 'bad'").fetchone() == (0,)


def test_a_large_patient_drop_keeps_the_old_batch(conn):
    many = [h for pid in PATIENTS[:5] for h in history(pid)]
    g.write_batch(conn, g.vitals_rows(many, "UTC"), "five", "s")
    with pytest.raises(ValueError, match="4 of the 5 patients"):
        g.write_batch(conn, g.vitals_rows(history(PATIENTS[0]), "UTC"), "one", "s")
    assert conn.execute("SELECT count(*) FROM vitals.patients").fetchone() == (5,)
    assert conn.execute("SELECT count(*) FROM vitals.sync_batches WHERE batch_id = 'one'").fetchone() == (0,)


def test_an_intended_drop_can_be_allowed(conn):
    many = [h for pid in PATIENTS[:5] for h in history(pid)]
    g.write_batch(conn, g.vitals_rows(many, "UTC"), "five-again", "s")
    g.write_batch(conn, g.vitals_rows(history(PATIENTS[0]), "UTC"), "study-ended", "s", allow_patient_drop=True)
    assert conn.execute("SELECT patient_id FROM vitals.patients").fetchall() == [(PATIENTS[0],)]
