"""The requests that a load can consist of.

Every operation builds one HTTP request for a random patient. ``params`` lists its settings and defaults:

- ``window_days``: length of the requested time range
- ``position``: ``latest`` ends the range at the patient's last reading, ``random`` puts it anywhere
- ``measurement``: one type, ``all`` types together, or ``random`` for a new type in every request; types with many
  readings are picked more often
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from random import Random
from typing import Any
from urllib.parse import urlencode

import orjson

UPLOAD = "upload"
DAY = 86_400
ALL_TYPES, RANDOM_TYPE = "all", "random"


@dataclass(frozen=True, slots=True)
class Patient:
    patient_id: str
    case_id: str
    first: int  # UTC seconds of the first and last stored reading
    last: int
    measurements: Mapping[str, int]  # number of stored readings per type


@dataclass(frozen=True, slots=True)
class Request:
    url: str
    method: str = "GET"
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes | None = None
    keep_body: bool = False
    after: str | None = None  # requests with the same value are sent one after the other, like one phone does


@dataclass(frozen=True, slots=True)
class Access:
    """Addresses and credentials of the platform."""

    gateway: str
    db_lord: str
    clickhouse: str
    session: Mapping[str, str]  # web session of an administrator
    operator: Mapping[str, str]  # db_lord service header
    reader: Mapping[str, str]  # ClickHouse user of db_lord


@dataclass(frozen=True, slots=True)
class Operation:
    description: str
    build: Callable[[Access, Patient, Random, Mapping[str, Any]], Request] | None
    params: Mapping[str, Any] = field(default_factory=dict)
    needs_patient: bool = True


def measurement(patient: Patient, rng: Random, params: Mapping[str, Any]) -> str | None:
    """The type to ask for, or None for all of them."""
    if params["measurement"] == RANDOM_TYPE:
        [picked] = rng.choices([*patient.measurements], [*patient.measurements.values()])
        return picked
    return None if params["measurement"] == ALL_TYPES else params["measurement"]


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")


def window(patient: Patient, rng: Random, params: Mapping[str, Any]) -> tuple[int, int]:
    length = int(params["window_days"] * DAY)
    end = patient.last + 1
    if params["position"] == "random":
        end = rng.randint(min(patient.first + length, end), end)
    elif params["position"] != "latest":
        raise ValueError(f"Unknown position {params['position']!r}")
    return end - length, end


def _range(patient: Patient, rng: Random, params: Mapping[str, Any]) -> dict[str, str]:
    start, end = window(patient, rng, params)
    return {"start": _iso(start), "end": _iso(end)}


def _query(base: str, values: Mapping[str, Any]) -> str:
    return f"{base}?{urlencode({key: value for key, value in values.items() if value not in (None, '')})}"


def _dashboard(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    values = {**_range(patient, rng, params), "maxPoints": params["max_points"]}
    return Request(_query(f"{access.gateway}/api/cases/{patient.case_id}/telemetry", values), headers=access.session)


def _latest(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    return Request(f"{access.gateway}/api/cases/{patient.case_id}/telemetry/latest", headers=access.session)


def _cases(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    return Request(f"{access.gateway}/api/cases", headers=access.session)


def _db_lord(path: str) -> Callable[[Access, Patient, Random, Mapping[str, Any]], Request]:
    def build(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
        values = {
            **_range(patient, rng, params),
            "device-id": patient.patient_id,
            "measurement": measurement(patient, rng, params),
            "limit": params.get("limit"),
        }
        return Request(_query(f"{access.db_lord}/telemetry/{path}", values), headers=access.operator)

    return build


GRAPHQL = """query($query: TelemetryQueryInput!) {
  telemetry(query: $query) { hasMore nextEnd items { timestamp measurement tags fields } }
}"""


def _graphql(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    query = {
        **_range(patient, rng, params),
        "tags": [{"key": "device-id", "match": {"value": patient.patient_id}}],
        "limit": params["limit"],
    }
    if picked := measurement(patient, rng, params):
        query["measurement"] = picked
    headers = {**access.operator, "Content-Type": "application/json"}
    body = orjson.dumps({"query": GRAPHQL, "variables": {"query": query}})
    return Request(f"{access.db_lord}/graphql", "POST", headers, body, keep_body=True)


def _extraction(path: str) -> Callable[[Access, Patient, Random, Mapping[str, Any]], Request]:
    def build(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
        values = {
            **_range(patient, rng, params),
            "patient_id": patient.patient_id if params.get("scope", "patient") == "patient" else None,
            "measurement": measurement(patient, rng, params),
            "limit": params.get("limit"),
        }
        return Request(_query(f"{access.gateway}/api/extraction/v1/{path}", values), headers=access.session)

    return build


def _types(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    return Request(f"{access.gateway}/api/extraction/v1/measurements/types", headers=access.session)


SQL = {
    "daily_mean": """
        SELECT toDate(started_at) AS day, measurement, count(), avg(value)
        FROM analytics.readings FINAL
        WHERE patient_id = {patient:UUID} AND started_at >= fromUnixTimestamp64Nano({start:Int64})
            AND started_at < fromUnixTimestamp64Nano({end:Int64})
        GROUP BY day, measurement ORDER BY day, measurement""",
    "cohort_hourly_heart_rate": """
        SELECT toHour(started_at) AS hour, uniq(patient_id), count(),
               quantiles(0.05, 0.5, 0.95)(value)
        FROM analytics.readings FINAL
        WHERE measurement = 'heart-rate' AND started_at >= fromUnixTimestamp64Nano({start:Int64})
            AND started_at < fromUnixTimestamp64Nano({end:Int64})
        GROUP BY hour ORDER BY hour""",
    "cohort_daily_steps": """
        SELECT patient_id, day, sum(value) FROM (
            SELECT patient_id, toDate(started_at) AS day, value
            FROM analytics.readings FINAL
            WHERE measurement = 'steps' AND started_at >= fromUnixTimestamp64Nano({start:Int64})
                AND started_at < fromUnixTimestamp64Nano({end:Int64})
        ) GROUP BY patient_id, day ORDER BY patient_id, day""",
}


def _sql(access: Access, patient: Patient, rng: Random, params: Mapping[str, Any]) -> Request:
    start, end = window(patient, rng, params)
    values = {
        "param_patient": patient.patient_id,
        "param_start": start * 10**9,
        "param_end": end * 10**9,
        "default_format": "JSONCompactEachRow",
    }
    return Request(_query(access.clickhouse, values), "POST", access.reader, SQL[params["query"]].encode())


_WINDOW = {"window_days": 7, "position": "latest"}
_READ = {**_WINDOW, "measurement": ALL_TYPES}
_READ_TYPE = {**_WINDOW, "measurement": RANDOM_TYPE}
OPERATIONS: dict[str, Operation] = {
    UPLOAD: Operation("App upload through the import service", None, needs_patient=False),
    "dashboard": Operation("Patient charts in the web app", _dashboard, {**_WINDOW, "max_points": 1000}),
    "latest": Operation("Time of a patient's newest reading, for the web app", _latest),
    "cases": Operation("Case list in the web app", _cases),
    "page": Operation("One page of readings from db_lord", _db_lord(""), {**_READ_TYPE, "limit": 1000}),
    "stream": Operation("All readings of a range from db_lord as NDJSON", _db_lord("stream"), _READ),
    "graphql": Operation("One page of readings through GraphQL", _graphql, {**_READ_TYPE, "limit": 1000}),
    "types": Operation("List of measurement types, extraction API", _types),
    "extract": Operation("One page, extraction API", _extraction("measurements"), {**_READ_TYPE, "limit": 1000}),
    "reconcile": Operation("Source comparison, extraction API", _extraction("measurements/reconciled"), _READ_TYPE),
    "export_csv": Operation(
        "CSV export, extraction API; scope is patient or all", _extraction("measurements/export.csv"),
        {**_READ, "scope": "patient"},
    ),
    "export_parquet": Operation(
        "Parquet export, extraction API; scope is patient or all", _extraction("measurements/export.parquet"),
        {**_READ, "scope": "patient"},
    ),
    "export_fhir": Operation(
        "FHIR export, extraction API; scope is patient or all", _extraction("measurements/export.fhir"),
        {**_READ, "scope": "patient"},
    ),
    "sql": Operation(f"Analysis query in ClickHouse: {', '.join(SQL)}", _sql, {**_WINDOW, "query": "daily_mean"}),
}  # fmt: skip
