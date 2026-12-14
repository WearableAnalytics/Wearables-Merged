"""Patients as the chat and the pages see them. Vitals come only through `VitalsReader`; display names are the mock
labels in `patient_context.profiles` (real names stay in db_lord and are never stored here)."""

from datetime import date

from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from .ports import VitalsReader


class ReaderPatientLookup:
    """PatientLookup over the serving data: the patient's latest complete night."""

    def __init__(self, reader: VitalsReader) -> None:
        self.reader = reader

    def last_night(self, patient_id: str) -> date | None:
        patient = self.reader.patient(patient_id)
        return patient.last_complete_night if patient else None


class PatientOut(BaseModel):
    patient_id: str
    display_name: str | None
    last_night: date | None


def list_patients(pool: ConnectionPool, reader: VitalsReader) -> list[PatientOut]:
    ids = reader.patient_ids()
    with pool.connection() as conn:
        names = dict(
            conn.execute(
                "SELECT patient_id, display_name FROM patient_context.profiles WHERE patient_id = ANY(%s)", (ids,)
            ).fetchall()
        )
    lookup = ReaderPatientLookup(reader)
    return [PatientOut(patient_id=p, display_name=names.get(p), last_night=lookup.last_night(p)) for p in ids]
