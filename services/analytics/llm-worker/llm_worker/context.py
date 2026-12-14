"""Documented context of a patient (conditions, medications, encounters, notes) and the names the pages show.

Read up to a moment (`as_of`): nothing written after the period a question is about is given to the model. Standing
facts (no time) always come first; of the dated entries only the latest `limit` are returned, oldest first.
Times are wall-clock times of the patient (`patient_context.entries.ts` has no zone).
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from psycopg.rows import class_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict

MAX_ENTRIES = 20


class ContextEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: int
    kind: Literal["condition", "medication", "encounter", "note"]
    ts: datetime | None
    text: str


@runtime_checkable
class ContextReader(Protocol):
    def entries(self, patient_id: str, as_of: datetime, limit: int = MAX_ENTRIES) -> list[ContextEntry]: ...

    def display_names(self) -> dict[str, str]:
        """display name -> patient_id (mock patients only, for now); used to keep names out of prompts."""
        ...


def _select(entries: Iterable[ContextEntry], as_of: datetime, limit: int) -> list[ContextEntry]:
    entries = list(entries)
    standing = sorted((e for e in entries if e.ts is None), key=lambda e: e.entry_id)
    dated = sorted((e for e in entries if e.ts is not None and e.ts <= as_of), key=lambda e: (e.ts, e.entry_id))
    room = max(limit - len(standing), 0)
    return standing + (dated[-room:] if room else [])


class PgContextReader:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def entries(self, patient_id: str, as_of: datetime, limit: int = MAX_ENTRIES) -> list[ContextEntry]:
        with self.pool.connection() as conn, conn.cursor(row_factory=class_row(ContextEntry)) as cur:
            rows = cur.execute(
                """SELECT entry_id, kind, ts, text FROM patient_context.entries
                   WHERE patient_id = %s AND (ts IS NULL OR ts <= %s)""",
                (patient_id, as_of.replace(tzinfo=None)),
            ).fetchall()
        return _select(rows, as_of.replace(tzinfo=None), limit)

    def display_names(self) -> dict[str, str]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT display_name, patient_id FROM patient_context.profiles WHERE display_name IS NOT NULL"
            ).fetchall()
        return dict(rows)


class InMemoryContextReader:
    """The context of the mock scenarios, without a database (tests, and the pages' stub)."""

    def __init__(self, scenarios: Iterable = ()):
        self._entries: dict[str, list[ContextEntry]] = {}
        self._names: dict[str, str] = {}
        for s in scenarios:
            self._names[s.patient.label] = s.patient.id
            self._entries[s.patient.id] = [
                ContextEntry(entry_id=e.id, kind=e.kind, ts=e.ts, text=e.text.strip()) for e in s.context
            ]

    def entries(self, patient_id: str, as_of: datetime, limit: int = MAX_ENTRIES) -> list[ContextEntry]:
        return _select(self._entries.get(patient_id, []), as_of.replace(tzinfo=None), limit)

    def display_names(self) -> dict[str, str]:
        return dict(self._names)
