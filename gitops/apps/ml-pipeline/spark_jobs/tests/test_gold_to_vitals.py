"""gold_to_vitals: the mapping from gold rows (synthetic gold_daily and gold_features) to the worker's vitals tables,
and the write into a real PostgreSQL with the worker's own schema (services/analytics/llm-worker/llm_worker/sql/schema.sql).

The mapping tests need no Spark (one catalog check uses silver_to_gold's feature list and is skipped without pyspark).
The database tests need Docker; they are skipped without it:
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


def feature(pid, day, name, value, n=None, coverage=1.0, median=None, scale=None, baseline_n=0, z=None):
    return {"patient_id": pid, "day": day, "feature": name, "value": value, "n": n, "coverage": coverage,
            "baseline_median": median, "baseline_scale": scale, "baseline_n": baseline_n, "z": z}


def gold(pid=P1, days=30, platform="apple_health", **values):
    """(gold_daily, gold_features) for days days from START; values: feature -> value on every day (default steps_total
    8000 and resting_hr 60)."""
    values = values or {"steps_total": 8000.0, "resting_hr": 60.0}
    dates = [START + timedelta(days=i) for i in range(days)]
    daily = [{"patient_id": pid, "day": d, "source_platform": platform, "bedtime": -1.0, "wake_time": 7.0}
             for d in dates]
    return daily, [feature(pid, d, f, v) for d in dates for f, v in values.items()]


def rows_of(*golds, time_zone="UTC"):
    return g.vitals_rows([r for d, _ in golds for r in d], [f for _, fs in golds for f in fs], time_zone)


def table(rows, name):
    return [dict(zip(g.TABLES[name], r)) for r in rows.tables[name]]


def test_catalog_matches_the_worker():
    catalog = yaml.safe_load((WORKER / "vitals" / "catalog.yaml").read_text())
    assert g.CATALOG_VERSION == catalog["version"]
    s2g = pytest.importorskip("silver_to_gold")
    for f in s2g.BASELINE_FEATURES:  # every gold feature is a worker metric, with the same floor of the spread
        metric = catalog["metrics"][g.METRIC_NAMES.get(f, f)]
        assert metric["min_scale"] == s2g.MIN_SCALE[f], f
        name, kind, _ = g.offer(g.METRIC_NAMES.get(f, f))
        if kind == "series":  # the worker finds it through the series it is computed from
            assert metric["source_series"] == name and name in catalog["series"], f
        else:
            assert name == g.METRIC_NAMES.get(f, f) and "source_series" not in metric, f


def test_patient_source_and_offers():
    rows = rows_of(gold(steps_total=8000.0, resting_hr=60.0, spo2=96.0, sleep_minutes=420.0, hrv_sdnn=40.0,
                        active_hours=3.0))
    assert table(rows, "vitals.patients") == [
        {"patient_id": P1, "timezone": "UTC", "last_complete_night": START + timedelta(days=29),  # the latest day
         "last_data_at": None}]
    (source,) = table(rows, "vitals.sources")
    assert (source["platform"], source["device_class"], source["first_seen"]) == ("apple_health", "watch", START)
    assert {(o["name"], o["kind"], o["context"]) for o in table(rows, "vitals.source_offers")} == {
        ("steps", "series", "any"), ("hr", "series", "any"), ("spo2", "series", "any"),
        ("sleep_minutes", "summary", "sleep"), ("hrv_sdnn", "summary", "sleep")}
    assert (rows.covers_from, rows.covers_to) == (START, START + timedelta(days=29))
    assert {d[1] for d in rows.tables["vitals.daily_values"]} == {
        "steps", "rhr", "spo2", "sleep_minutes", "hrv_sdnn", "active_hours"}


def test_a_metric_never_delivered_is_not_offered():
    rows = rows_of(gold(days=3, steps_total=5000.0, spo2=None, hrv_rmssd=float("nan")))  # NaN: pandas-style null
    assert [o[2] for o in rows.tables["vitals.source_offers"]] == ["steps"]
    assert {d[1] for d in rows.tables["vitals.daily_values"]} == {"steps"}


def test_values_and_baseline_are_copied_from_gold():
    daily, _ = gold(days=1)
    rows = g.vitals_rows(daily, [feature(P1, START, "spo2", 94.0, n=12, coverage=1.0, median=96.0, scale=1.0,
                                         baseline_n=20, z=-2.0)], "UTC")
    (spo2,) = table(rows, "vitals.daily_values")
    assert spo2 == {"patient_id": P1, "metric": "spo2", "day": START, "value": 94.0, "n": 12, "coverage": 1.0,
                    "kind": "series", "source_key": "watch", "baseline_median": 96.0, "baseline_scale": 1.0,
                    "baseline_n": 20, "z": -2.0}


def test_missing_value_is_a_row_without_value():
    daily, features = gold(days=2)
    features[-2].update(value=None, coverage=0.25)  # steps of the last day: worn 6 h, no value
    steps = [d for d in table(g.vitals_rows(daily, features), "vitals.daily_values") if d["metric"] == "steps"]
    assert (steps[-1]["value"], steps[-1]["coverage"], steps[-1]["z"]) == (None, 0.25, None)


def test_gold_names_become_the_worker_metric_names():
    rows = rows_of(gold(days=1, steps_total=1.0, resting_hr=2.0, awake_hr=3.0, bedtime=-1.0))
    assert {d[1] for d in rows.tables["vitals.daily_values"]} == {"steps", "rhr", "awake_hr", "bedtime"}
    kinds = {d[1]: d[6] for d in rows.tables["vitals.daily_values"]}
    assert kinds == {"steps": "series", "rhr": "series", "awake_hr": "series", "bedtime": "summary"}


def test_sleep_episode_in_local_time():
    daily, features = gold(days=1)
    daily[0].update(day=date(2026, 7, 1), bedtime=-1.5, wake_time=7.25)
    rows = g.vitals_rows(daily, features, "Europe/Berlin")
    (ep,) = table(rows, "vitals.episodes")
    # 22:30 on 30 June to 07:15 on 1 July, Berlin summer time (UTC+2)
    assert ep["start_at"] == datetime(2026, 6, 30, 20, 30, tzinfo=timezone.utc)
    assert ep["end_at"] == datetime(2026, 7, 1, 5, 15, tzinfo=timezone.utc)
    assert (ep["kind"], ep["inferred"]) == ("sleep", True)
    assert table(rows, "vitals.patients")[0]["last_complete_night"] == date(2026, 7, 1)  # gold days are complete


def test_patient_ids_that_are_not_uuids_are_skipped():
    rows = rows_of(gold(), gold("deployment-check"))
    assert [p[0] for p in rows.tables["vitals.patients"]] == [P1] and rows.skipped_patients == 1
    assert {d[0] for d in rows.tables["vitals.daily_values"]} == {P1}


def test_empty_gold_is_refused():
    with pytest.raises(ValueError):
        g.write_batch(None, g.vitals_rows([], []), "b", "s")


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
    first = rows_of(gold(P1), gold(P2))
    g.write_batch(conn, first, "b1", "lakefs://lake-gold@c1")
    second = rows_of(gold(P1, steps_total=2000.0))
    g.write_batch(conn, second, "b2", "lakefs://lake-gold@c2")

    count = lambda t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    for t, rows in second.tables.items():
        assert count(t) == len(rows), t
    assert conn.execute("SELECT DISTINCT batch_id FROM vitals.daily_values").fetchall() == [("b2",)]
    assert conn.execute("SELECT batch_id, status, source FROM vitals.sync_batches ORDER BY 1").fetchall() == [
        ("b1", "committed", "lakefs://lake-gold@c1"), ("b2", "committed", "lakefs://lake-gold@c2")]


def test_a_failed_write_keeps_the_old_batch(conn):
    g.write_batch(conn, rows_of(gold(P1)), "ok", "s")
    broken = rows_of(gold(P1))
    broken.tables["vitals.daily_values"].append(broken.tables["vitals.daily_values"][0])  # duplicate key
    import psycopg

    with pytest.raises(psycopg.errors.UniqueViolation):
        g.write_batch(conn, broken, "bad", "s")
    assert conn.execute("SELECT DISTINCT batch_id FROM vitals.patients").fetchall() == [("ok",)]
    assert conn.execute("SELECT count(*) FROM vitals.sync_batches WHERE batch_id = 'bad'").fetchone() == (0,)


def test_a_large_patient_drop_keeps_the_old_batch(conn):
    many = rows_of(*(gold(pid) for pid in PATIENTS[:5]))
    g.write_batch(conn, many, "five", "s")
    with pytest.raises(ValueError, match="4 of the 5 patients"):
        g.write_batch(conn, rows_of(gold(PATIENTS[0])), "one", "s")
    assert conn.execute("SELECT count(*) FROM vitals.patients").fetchone() == (5,)
    assert conn.execute("SELECT count(*) FROM vitals.sync_batches WHERE batch_id = 'one'").fetchone() == (0,)


def test_an_intended_drop_can_be_allowed(conn):
    g.write_batch(conn, rows_of(*(gold(pid) for pid in PATIENTS[:5])), "five-again", "s")
    g.write_batch(conn, rows_of(gold(PATIENTS[0])), "study-ended", "s", allow_patient_drop=True)
    assert conn.execute("SELECT patient_id FROM vitals.patients").fetchall() == [(PATIENTS[0],)]
