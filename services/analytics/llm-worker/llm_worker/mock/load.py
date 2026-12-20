"""Write the expanded mock scenarios into the serving tables as one committed batch, replacing what was there."""

from collections.abc import Sequence
from dataclasses import astuple, fields
from datetime import timedelta

from psycopg import Connection

from ..vitals.catalog import catalog
from .expand import Bucket, DailyValue, Episode, OfferRow, PatientRow, SourceRow, expand
from .scenario import Scenario, latest_night

DAYS, SERIES_DAYS = 31, 14  # 14 nights to ask about plus the nights before them; buckets for the last two weeks

_VITALS = (
    "vitals.daily_values, vitals.series_5min, vitals.episodes, vitals.source_offers, vitals.sources, vitals.patients"
)


def load_mock(
    conn: Connection, scenarios: Sequence[Scenario], batch_id: str, days: int = DAYS, series_days: int = SERIES_DAYS
) -> None:
    today = latest_night(scenarios)
    rows = [expand(s, today=today, days=days, series_days=series_days) for s in scenarios]
    with conn.transaction():
        conn.execute(f"TRUNCATE {_VITALS}, vitals.sync_batches, patient_context.entries, patient_context.profiles")
        conn.execute(
            "INSERT INTO vitals.sync_batches (batch_id, catalog_version, source, covers_from, covers_to, status)"
            " VALUES (%s, %s, %s, %s, %s, 'staged')",
            (batch_id, catalog().version, f"mock:{len(scenarios)} scenarios", today - timedelta(days=days - 1), today),
        )
        _copy(conn, "vitals.patients", PatientRow, [r.patient for r in rows], batch_id)
        _copy(conn, "vitals.sources", SourceRow, [r.source for r in rows], batch_id)
        _copy(conn, "vitals.source_offers", OfferRow, [o for r in rows for o in r.offers], batch_id)
        _copy(conn, "vitals.episodes", Episode, [e for r in rows for e in r.episodes], batch_id)
        _copy(conn, "vitals.series_5min", Bucket, [b for r in rows for b in r.series], batch_id)
        _copy(conn, "vitals.daily_values", DailyValue, [d for r in rows for d in r.daily], batch_id)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO patient_context.profiles (patient_id, birth_year, sex, display_name)"
                " VALUES (%s, %s, %s, %s)",
                [(s.patient.id, s.patient.birth_year, s.patient.sex, s.patient.label) for s in scenarios],
            )
            cur.executemany(
                "INSERT INTO patient_context.entries (entry_id, patient_id, kind, ts, text)"
                " VALUES (%s, %s, %s, %s, %s)",
                [(e.id, s.patient.id, e.kind, e.ts, e.text.strip()) for s in scenarios for e in s.context],
            )
        conn.execute(
            "UPDATE vitals.sync_batches SET status = 'committed', committed_at = now() WHERE batch_id = %s", (batch_id,)
        )


def _copy(conn: Connection, table: str, row_type: type, rows: list, batch_id: str) -> None:
    columns = [f.name for f in fields(row_type)] + ["batch_id"]
    with conn.cursor() as cur, cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row((*astuple(row), batch_id))
