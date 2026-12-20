"""Contract tests for the ports. A real implementation passes the same tests as its fake:

    class TestPgRuleSource(RuleSourceContract):
        @pytest.fixture
        def builder(self, pool):
            return PgRuleSourceBuilder(pool)   # writes cohorts and rules, `.source` reads them

A builder seeds data the way the real system would and exposes the port under test as `.source`.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Protocol

import pytest

from ..ports import PatientLookup, RuleSource, VitalsReader
from ..scheduler.rule import RuleSpec


class RuleSourceBuilder(Protocol):
    @property
    def source(self) -> RuleSource: ...

    def add_cohort(self, patient_ids: list[str]) -> int: ...

    def add_rule(self, spec: RuleSpec, status: str = "active") -> int: ...

    def add_version(self, rule_id: int, spec: RuleSpec) -> int: ...

    def set_status(self, rule_id: int, status: str) -> None: ...

    def mute(self, rule_id: int, until: datetime | None) -> None: ...


class PatientLookupBuilder(Protocol):
    @property
    def source(self) -> PatientLookup: ...

    def add_nights(self, patient_id: str, nights: list[date]) -> None: ...


def _spec(cohort_id: int, name: str = "Ward 3") -> RuleSpec:
    return RuleSpec.model_validate(
        {
            "kind": "watch_rule",
            "schema_version": 1,
            "name": name,
            "cohort_id": cohort_id,
            "metrics": ["rhr"],
            "expect": {"conditions": [{"signal": "rhr", "op": ">=", "z": 2}]},
            "schedule": {"timezone": "Europe/Berlin", "shifts": ["06:00", "14:00", "22:00"]},
        }
    )


A = "00000000-0000-4000-8000-000000000001"
B = "00000000-0000-4000-8000-000000000002"


class RuleSourceContract:
    """Subclass with a `builder` fixture returning a RuleSourceBuilder."""

    @pytest.fixture
    def builder(self) -> RuleSourceBuilder:
        raise NotImplementedError

    def test_unknown_ids(self, builder):
        assert builder.source.rule(999) is None
        assert builder.source.version(999, 1) is None
        assert builder.source.cohort_patients(999) == []

    def test_a_new_rule_is_at_version_one(self, builder):
        cohort = builder.add_cohort([A, B])
        rule_id = builder.add_rule(_spec(cohort))

        state = builder.source.rule(rule_id)
        assert (state.rule_id, state.status, state.current_version, state.muted_until) == (rule_id, "active", 1, None)
        assert builder.source.version(rule_id, 1) == _spec(cohort)
        assert builder.source.version(rule_id, 2) is None

    def test_cohort_patients_keep_their_order(self, builder):
        cohort = builder.add_cohort([B, A])

        assert builder.source.cohort_patients(cohort) == [B, A]

    def test_a_new_version_leaves_the_old_one_unchanged(self, builder):
        cohort = builder.add_cohort([A])
        rule_id = builder.add_rule(_spec(cohort, "v1"))

        assert builder.add_version(rule_id, _spec(cohort, "v2")) == 2

        assert builder.source.rule(rule_id).current_version == 2
        assert builder.source.version(rule_id, 1).name == "v1"
        assert builder.source.version(rule_id, 2).name == "v2"

    def test_status_and_mute_are_current(self, builder):
        cohort = builder.add_cohort([A])
        rule_id = builder.add_rule(_spec(cohort))
        until = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)

        builder.set_status(rule_id, "paused")
        builder.mute(rule_id, until)

        state = builder.source.rule(rule_id)
        assert (state.status, state.muted_until) == ("paused", until)


class PatientLookupContract:
    """Subclass with a `builder` fixture returning a PatientLookupBuilder."""

    @pytest.fixture
    def builder(self) -> PatientLookupBuilder:
        raise NotImplementedError

    def test_unknown_patient(self, builder):
        assert builder.source.last_night(A) is None

    def test_last_night_is_the_latest_night_with_data(self, builder):
        builder.add_nights(A, [date(2026, 3, 12), date(2026, 3, 14), date(2026, 3, 13)])
        builder.add_nights(B, [date(2026, 3, 20)])

        assert builder.source.last_night(A) == date(2026, 3, 14)


class VitalsReaderBuilder(Protocol):
    @property
    def source(self) -> VitalsReader: ...

    def load(self, scenarios, days: int, series_days: int) -> None:
        """Make the mock scenarios (mock/scenario.py) readable, the way load-mock would."""


class VitalsReaderContract:
    """Subclass with a `builder` fixture returning a VitalsReaderBuilder. Uses the bundled mock scenarios, whose data
    ends on 2026-03-14 (Europe/Berlin)."""

    TODAY = date(2026, 3, 14)

    @pytest.fixture
    def builder(self) -> VitalsReaderBuilder:
        raise NotImplementedError

    @pytest.fixture
    def reader(self, builder):
        from ..mock.scenario import bundled

        builder.load(bundled(), days=3, series_days=1)
        return builder.source

    @staticmethod
    def _id(device: str) -> str:
        from ..mock.scenario import bundled

        return next(s.patient.id for s in bundled() if s.device == device)

    def test_unknown_patient(self, reader):
        assert reader.patient(A.replace("0001", "9999")) is None
        assert reader.daily(["nobody"], self.TODAY, self.TODAY) == []

    def test_patient_ids(self, reader):
        from ..mock.scenario import bundled

        assert reader.patient_ids() == sorted(s.patient.id for s in bundled())

    def test_patient_state_and_devices(self, reader):
        patient = reader.patient(self._id("garmin"))

        assert (patient.timezone, patient.last_complete_night) == ("Europe/Berlin", self.TODAY)
        assert [s.device_class for s in patient.sources] == ["watch"]
        assert any(o.name == "spo2" and o.context == "sleep" and o.interval_s == 60 for o in patient.sources[0].offers)

    @pytest.mark.parametrize(
        ("device", "metric", "kind"),
        [
            ("garmin", "spo2", "series"),
            ("garmin", "skin_temp_delta", None),
            ("apple_watch", "hrv_sdnn", "summary"),
            ("whoop", "steps", None),
            ("google_health", "resp_rate", "summary"),
        ],
    )
    def test_metric_availability(self, reader, device, metric, kind):
        assert reader.patient(self._id(device)).metric_kind(metric) == kind

    def test_daily_values_in_range_and_order(self, reader):
        pid = self._id("garmin")
        rows = reader.daily([pid], self.TODAY - timedelta(days=1), self.TODAY, metrics=["spo2", "rhr"])

        assert [(r.metric, r.day) for r in rows] == [
            ("rhr", self.TODAY - timedelta(days=1)),
            ("rhr", self.TODAY),
            ("spo2", self.TODAY - timedelta(days=1)),
            ("spo2", self.TODAY),
        ]
        assert {r.unit for r in rows} == {"bpm", "%"}
        assert all(r.kind == "series" and r.source_key for r in rows)

    def test_a_missing_value_is_a_row(self, reader):
        from ..mock.scenario import bundled

        pid = next(s.patient.id for s in bundled() if s.name == "missing_coverage")
        (spo2,) = reader.daily([pid], self.TODAY, self.TODAY, metrics=["spo2"])

        assert (spo2.value, spo2.coverage, spo2.z) == (None, 0.0, None)

    def test_daily_for_several_patients(self, reader):
        ids = [self._id("garmin"), self._id("whoop")]
        rows = reader.daily(ids, self.TODAY, self.TODAY, metrics=["rhr"])

        assert [r.patient_id for r in rows] == sorted(ids)

    def test_series_is_half_open_and_ordered(self, reader):
        pid = self._id("garmin")
        start = datetime(2026, 3, 13, 22, 0, tzinfo=UTC)  # 23:00 Berlin
        rows = reader.series(pid, start, start + timedelta(hours=1), signals=["spo2", "hr"])

        assert {r.signal for r in rows} == {"hr", "spo2"}
        assert [r.bucket_start for r in rows if r.signal == "hr"] == [
            start + timedelta(minutes=5 * i) for i in range(12)
        ]
        assert rows == sorted(rows, key=lambda r: (r.signal, r.bucket_start))
        assert all(r.context == "sleep" for r in rows)

    def test_summary_only_device_has_no_series(self, reader):
        start = datetime(2026, 3, 13, 22, 0, tzinfo=UTC)
        assert reader.series(self._id("whoop"), start, start + timedelta(hours=8)) == []

    def test_episodes_overlapping_the_range(self, reader):
        pid = self._id("garmin")
        rows = reader.episodes(pid, datetime(2026, 3, 14, 5, 0, tzinfo=UTC), datetime(2026, 3, 14, 6, 0, tzinfo=UTC))

        assert [(e.kind, e.end_at) for e in rows] == [("sleep", datetime(2026, 3, 14, 6, 0, tzinfo=UTC))]
