"""Patients for the UI and the chat's data check, read through VitalsReader (plus mock display names)."""

from datetime import date

import pytest

from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled
from llm_worker.patients import ReaderPatientLookup, list_patients
from llm_worker.ports import PatientLookup
from llm_worker.testing.contracts import PatientLookupContract
from llm_worker.vitals.pg import PgVitalsReader

pytestmark = pytest.mark.integration


class PgPatientLookupBuilder:
    """Seeds `vitals.patients` the way the gold job would: the latest complete night per patient."""

    def __init__(self, pool):
        self.pool = pool
        self.source = ReaderPatientLookup(PgVitalsReader(pool))

    def add_nights(self, patient_id: str, nights: list[date]) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO vitals.sync_batches (batch_id, catalog_version, source, covers_from, covers_to, status)
                   VALUES ('t', 1, 'test', '2026-01-01', '2026-12-31', 'committed') ON CONFLICT DO NOTHING"""
            )
            conn.execute(
                """INSERT INTO vitals.patients (patient_id, timezone, last_complete_night, batch_id)
                   VALUES (%s, 'Europe/Berlin', %s, 't')
                   ON CONFLICT (patient_id) DO UPDATE
                   SET last_complete_night =
                       greatest(vitals.patients.last_complete_night, excluded.last_complete_night)""",
                (patient_id, max(nights)),
            )


class TestReaderPatientLookup(PatientLookupContract):
    @pytest.fixture
    def builder(self, pool):
        return PgPatientLookupBuilder(pool)


def test_is_a_patient_lookup(pool):
    assert isinstance(ReaderPatientLookup(PgVitalsReader(pool)), PatientLookup)


def test_list_patients_with_names_and_last_night(pool):
    with pool.connection() as conn:
        load_mock(conn, bundled(), batch_id="t", days=3, series_days=0)

    patients = list_patients(pool, PgVitalsReader(pool))

    assert [p.patient_id for p in patients] == sorted(s.patient.id for s in bundled())
    labels = {s.patient.id: s.patient.label for s in bundled()}
    assert all(p.display_name == labels[p.patient_id] and p.last_night == date(2026, 3, 14) for p in patients)
