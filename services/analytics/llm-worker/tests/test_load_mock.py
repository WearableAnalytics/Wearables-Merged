"""`load-mock` fills the serving tables from the bundled scenarios as one committed batch, and can run again."""

from datetime import date

import pytest

from llm_worker.__main__ import main
from llm_worker.commands import COMMANDS
from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled
from llm_worker.vitals.catalog import catalog

pytestmark = pytest.mark.integration


def count(conn, sql: str, *params) -> int:
    return conn.execute(sql, params or None).fetchone()[0]


def test_load_mock_is_a_command():
    assert "load-mock" in COMMANDS


def test_loads_every_patient_as_one_committed_batch(conn):
    load_mock(conn, bundled(), batch_id="mock-1", days=3, series_days=1)

    assert count(conn, "SELECT count(*) FROM vitals.patients") == len(bundled())
    assert conn.execute("SELECT status, catalog_version FROM vitals.sync_batches").fetchall() == [
        ("committed", catalog().version)
    ]
    assert count(conn, "SELECT count(DISTINCT day) FROM vitals.daily_values") == 3
    assert count(conn, "SELECT count(*) FROM vitals.series_5min") > 0
    assert count(conn, "SELECT count(*) FROM patient_context.profiles WHERE display_name LIKE 'P-%'") == len(bundled())


def test_last_complete_night(conn):
    load_mock(conn, bundled(), batch_id="mock-1", days=2, series_days=0)

    nights = {r[0] for r in conn.execute("SELECT last_complete_night FROM vitals.patients").fetchall()}
    assert nights == {date(2026, 3, 14)}


def test_summary_only_patients_have_no_series(conn):
    load_mock(conn, bundled(), batch_id="mock-1", days=2, series_days=1)

    whoop = [s.patient.id for s in bundled() if s.device == "whoop"]
    assert count(conn, "SELECT count(*) FROM vitals.series_5min WHERE patient_id = ANY(%s)", whoop) == 0
    assert (
        count(conn, "SELECT count(*) FROM vitals.source_offers WHERE patient_id = ANY(%s) AND kind = 'series'", whoop)
        == 0
    )


def test_running_again_replaces_the_data(conn):
    load_mock(conn, bundled(), batch_id="mock-1", days=2, series_days=1)
    first = count(conn, "SELECT count(*) FROM vitals.series_5min")

    load_mock(conn, bundled(), batch_id="mock-2", days=2, series_days=1)

    assert count(conn, "SELECT count(*) FROM vitals.series_5min") == first
    assert {r[0] for r in conn.execute("SELECT DISTINCT batch_id FROM vitals.daily_values").fetchall()} == {"mock-2"}


def test_command(postgres_dsn, monkeypatch, conn):
    monkeypatch.setenv("WORKER_DSN", postgres_dsn)

    assert main(["load-mock", "--days", "2", "--series-days", "0"]) == 0
    assert count(conn, "SELECT count(*) FROM vitals.patients") == len(bundled())


def test_the_command_can_end_the_data_on_a_given_night(postgres_dsn, monkeypatch, conn):
    monkeypatch.setenv("WORKER_DSN", postgres_dsn)

    assert main(["load-mock", "--days", "2", "--series-days", "0", "--end-night", "2026-12-11"]) == 0
    nights = {r[0] for r in conn.execute("SELECT DISTINCT last_complete_night FROM vitals.patients").fetchall()}
    assert max(nights) == date(2026, 12, 11)
