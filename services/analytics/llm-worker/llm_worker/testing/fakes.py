"""In-memory fakes of the ports and a settable clock, for tests and for running one side without the other."""

from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from ..ports import RuleState
from ..scheduler.rule import RuleSpec
from ..vitals.catalog import catalog
from ..vitals.model import DailyValue, Episode, Offer, PatientVitals, SeriesPoint, Source


class InMemoryRuleSource:
    """RuleSource and its own contract-test builder (`source` is itself).

    `from_yaml` reads a file for running the worker without the scheduler:

        cohorts: {12: [<patient_id>, ...]}
        rules:
          - {rule_id: 3, status: active, muted_until: null, versions: [<rule spec>, ...]}
    """

    def __init__(self) -> None:
        self._rules: dict[int, RuleState] = {}
        self._versions: dict[tuple[int, int], RuleSpec] = {}
        self._cohorts: dict[int, list[str]] = {}

    @classmethod
    def from_yaml(cls, path: str | Path) -> "InMemoryRuleSource":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        source = cls()
        for cohort_id, patient_ids in (data.get("cohorts") or {}).items():
            source._cohorts[int(cohort_id)] = list(patient_ids)
        for rule in data.get("rules") or []:
            versions = [RuleSpec.model_validate(v) for v in rule["versions"]]
            for number, spec in enumerate(versions, start=1):
                source._versions[(rule["rule_id"], number)] = spec
            source._rules[rule["rule_id"]] = RuleState(
                rule_id=rule["rule_id"],
                status=rule.get("status", "active"),
                current_version=len(versions),
                muted_until=rule.get("muted_until"),
            )
        return source

    # RuleSource

    def rule(self, rule_id: int) -> RuleState | None:
        return self._rules.get(rule_id)

    def version(self, rule_id: int, version: int) -> RuleSpec | None:
        return self._versions.get((rule_id, version))

    def cohort_patients(self, cohort_id: int) -> list[str]:
        return list(self._cohorts.get(cohort_id, []))

    # builder

    @property
    def source(self) -> "InMemoryRuleSource":
        return self

    def add_cohort(self, patient_ids: list[str]) -> int:
        cohort_id = len(self._cohorts) + 1
        self._cohorts[cohort_id] = list(patient_ids)
        return cohort_id

    def add_rule(self, spec: RuleSpec, status: str = "active") -> int:
        rule_id = len(self._rules) + 1
        self._rules[rule_id] = RuleState(rule_id=rule_id, status=status, current_version=1)
        self._versions[(rule_id, 1)] = spec
        return rule_id

    def add_version(self, rule_id: int, spec: RuleSpec) -> int:
        version = self._rules[rule_id].current_version + 1
        self._versions[(rule_id, version)] = spec
        self._rules[rule_id] = self._rules[rule_id].model_copy(update={"current_version": version})
        return version

    def set_status(self, rule_id: int, status: str) -> None:
        self._rules[rule_id] = self._rules[rule_id].model_copy(update={"status": status})

    def mute(self, rule_id: int, until: datetime | None) -> None:
        self._rules[rule_id] = self._rules[rule_id].model_copy(update={"muted_until": until})


class InMemoryPatientLookup:
    """PatientLookup and its own contract-test builder."""

    def __init__(self, nights: Mapping[str, Iterable[date]] | None = None) -> None:
        self._nights: dict[str, set[date]] = {p: set(n) for p, n in (nights or {}).items()}

    def last_night(self, patient_id: str) -> date | None:
        nights = self._nights.get(patient_id)
        return max(nights) if nights else None

    @property
    def source(self) -> "InMemoryPatientLookup":
        return self

    def add_nights(self, patient_id: str, nights: list[date]) -> None:
        self._nights.setdefault(patient_id, set()).update(nights)


class FixedClock:
    """A clock that only moves when told to: `clock()` is now, `clock.advance(minutes=30)` moves it."""

    def __init__(self, now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("FixedClock needs a time zone (e.g. datetime(..., tzinfo=UTC))")
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class InMemoryVitalsReader:
    """VitalsReader over the expanded mock scenarios, with no database; also its own contract-test builder.

    reader = InMemoryVitalsReader()
    reader.load(bundled(), days=31, series_days=14)
    """

    def __init__(self) -> None:
        self._patients: dict[str, PatientVitals] = {}
        self._daily: list[DailyValue] = []
        self._series: list[SeriesPoint] = []
        self._episodes: list[Episode] = []

    @property
    def source(self) -> "InMemoryVitalsReader":
        return self

    def load(self, scenarios, days: int, series_days: int, batch_id: str = "memory") -> None:
        from ..mock.expand import expand
        from ..mock.scenario import latest_night

        today = latest_night(scenarios)
        units = {name: m.unit for name, m in catalog().metrics.items()}
        self.__init__()
        for s in scenarios:
            rows = expand(s, today=today, days=days, series_days=series_days)
            src = rows.source
            offers = tuple(
                Offer(name=o.name, kind=o.kind, context=o.context, interval_s=o.median_interval_s) for o in rows.offers
            )
            self._patients[s.patient.id] = PatientVitals(
                **asdict(rows.patient),
                sources=(Source(**{k: v for k, v in asdict(src).items() if k != "patient_id"}, offers=offers),),
            )
            self._daily += [DailyValue(**asdict(d), unit=units[d.metric], batch_id=batch_id) for d in rows.daily]
            self._series += [SeriesPoint(**asdict(b)) for b in rows.series]
            self._episodes += [Episode(**asdict(e)) for e in rows.episodes]

    def patient_ids(self) -> list[str]:
        return sorted(self._patients)

    def patient(self, patient_id: str) -> PatientVitals | None:
        return self._patients.get(patient_id)

    def daily(self, patient_ids, start: date, end: date, metrics=None) -> list[DailyValue]:
        found = [
            d
            for d in self._daily
            if d.patient_id in patient_ids and start <= d.day <= end and (not metrics or d.metric in metrics)
        ]
        return sorted(found, key=lambda d: (d.patient_id, d.metric, d.day))

    def series(self, patient_id: str, start_at: datetime, end_at: datetime, signals=None) -> list[SeriesPoint]:
        found = [
            b
            for b in self._series
            if b.patient_id == patient_id
            and start_at <= b.bucket_start < end_at
            and (not signals or b.signal in signals)
        ]
        return sorted(found, key=lambda b: (b.signal, b.bucket_start))

    def episodes(self, patient_id: str, start_at: datetime, end_at: datetime, kinds=None) -> list[Episode]:
        found = [
            e
            for e in self._episodes
            if e.patient_id == patient_id
            and e.start_at < end_at
            and e.end_at > start_at
            and (not kinds or e.kind in kinds)
        ]
        return sorted(found, key=lambda e: e.start_at)
