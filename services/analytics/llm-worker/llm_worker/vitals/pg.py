"""`VitalsReader` on the PostgreSQL serving tables (sql/20_vitals.sql). The only module that queries `vitals.*`."""

from collections.abc import Sequence
from datetime import date, datetime

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .catalog import catalog
from .model import DailyValue, Episode, Offer, PatientVitals, SeriesPoint, Source


class PgVitalsReader:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def _rows(self, query: str, params: dict) -> list[dict]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(query, params).fetchall()

    def patient_ids(self) -> list[str]:
        return [r["patient_id"] for r in self._rows("SELECT patient_id FROM vitals.patients ORDER BY 1", {})]

    def patient(self, patient_id: str) -> PatientVitals | None:
        found = self._rows(
            "SELECT patient_id, timezone, last_complete_night, last_data_at FROM vitals.patients"
            " WHERE patient_id = %(p)s",
            {"p": patient_id},
        )
        if not found:
            return None
        sources = self._rows(
            "SELECT source_key, platform, device_class, label, first_seen, last_seen FROM vitals.sources"
            " WHERE patient_id = %(p)s ORDER BY source_key",
            {"p": patient_id},
        )
        offers = self._rows(
            "SELECT source_key, name, kind, context, median_interval_s FROM vitals.source_offers"
            " WHERE patient_id = %(p)s ORDER BY source_key, name, kind, context",
            {"p": patient_id},
        )
        return PatientVitals(
            **found[0],
            sources=tuple(
                Source(
                    **s,
                    offers=tuple(
                        Offer(name=o["name"], kind=o["kind"], context=o["context"], interval_s=o["median_interval_s"])
                        for o in offers
                        if o["source_key"] == s["source_key"]
                    ),
                )
                for s in sources
            ),
        )

    def daily(
        self, patient_ids: Sequence[str], start: date, end: date, metrics: Sequence[str] | None = None
    ) -> list[DailyValue]:
        rows = self._rows(
            "SELECT patient_id, metric, day, value, n, coverage, kind, source_key, baseline_median, baseline_scale,"
            " baseline_n, z, batch_id FROM vitals.daily_values"
            " WHERE patient_id = ANY(%(p)s) AND day BETWEEN %(s)s AND %(e)s"
            " AND (%(m)s::text[] IS NULL OR metric = ANY(%(m)s))"
            " ORDER BY patient_id, metric, day",
            {"p": list(patient_ids), "s": start, "e": end, "m": list(metrics) if metrics else None},
        )
        units = {name: m.unit for name, m in catalog().metrics.items()}
        return [DailyValue(**r, unit=units[r["metric"]]) for r in rows]

    def series(
        self, patient_id: str, start_at: datetime, end_at: datetime, signals: Sequence[str] | None = None
    ) -> list[SeriesPoint]:
        rows = self._rows(
            "SELECT patient_id, signal, bucket_start, mean, min, max, n, covered_s, context, source_key"
            " FROM vitals.series_5min WHERE patient_id = %(p)s AND bucket_start >= %(s)s AND bucket_start < %(e)s"
            " AND (%(g)s::text[] IS NULL OR signal = ANY(%(g)s)) ORDER BY signal, bucket_start",
            {"p": patient_id, "s": start_at, "e": end_at, "g": list(signals) if signals else None},
        )
        return [SeriesPoint(**r) for r in rows]

    def episodes(
        self, patient_id: str, start_at: datetime, end_at: datetime, kinds: Sequence[str] | None = None
    ) -> list[Episode]:
        rows = self._rows(
            "SELECT patient_id, kind, start_at, end_at, source_key, inferred FROM vitals.episodes"
            " WHERE patient_id = %(p)s AND start_at < %(e)s AND end_at > %(s)s"
            " AND (%(k)s::text[] IS NULL OR kind = ANY(%(k)s)) ORDER BY start_at",
            {"p": patient_id, "s": start_at, "e": end_at, "k": list(kinds) if kinds else None},
        )
        return [Episode(**r) for r in rows]
