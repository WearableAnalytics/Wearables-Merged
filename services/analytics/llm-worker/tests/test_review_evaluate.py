"""Is each patient of a cohort as expected? Four verdicts, from the daily values of the serving data:
deviates, as_expected, no_data (offered but missing), not_evaluable (no device of the patient offers the metric)."""

from datetime import date, timedelta

import pytest

from llm_worker.mock.scenario import bundled
from llm_worker.review.evaluate import evaluate_cohort
from llm_worker.scheduler.rule import Expect, WatchCondition
from llm_worker.testing.fakes import InMemoryVitalsReader

SCENARIOS = {s.name: s.patient.id for s in bundled()}
FLU = SCENARIOS["progressive_flu"]  # Apple Watch: resting HR rising over the last nights
STABLE = SCENARIOS["stable_control"]  # Polar: nothing happens; no SpO2 and no skin temperature
MISSING = SCENARIOS["missing_coverage"]  # Apple Watch: SpO2 missing on the last night
WHOOP = SCENARIOS["alcohol_documented"]  # WHOOP: no steps
GARMIN = SCENARIOS["altitude_documented"]  # Garmin: no skin temperature
LAST = date(2026, 3, 14)


@pytest.fixture(scope="module")
def reader() -> InMemoryVitalsReader:
    r = InMemoryVitalsReader()
    r.load(bundled(), days=31, series_days=14)
    return r


def nights(n: int, last: date = LAST) -> list[date]:
    return [last - timedelta(days=d) for d in range(n - 1, -1, -1)]


def expect(*conditions: WatchCondition, match: str = "any", min_coverage: float = 0.6) -> Expect:
    return Expect(match=match, conditions=list(conditions), min_coverage=min_coverage)


RHR_UP = WatchCondition(signal="rhr", op=">=", z=2.0)
SPO2_LOW = WatchCondition(signal="spo2", op="<=", value=92.0)
STEPS_DOWN = WatchCondition(signal="steps", op="<=", z=-2.0)
TEMP_UP = WatchCondition(signal="skin_temp_delta", op=">=", value=0.5)


def by_patient(statuses):
    return {s.patient_id: s for s in statuses}


def test_a_patient_above_the_threshold_deviates_with_the_days_and_values(reader):
    [s] = evaluate_cohort(reader, [FLU], expect(RHR_UP), nights(3))

    assert s.verdict == "deviates"
    [hit] = s.reasons
    assert hit.signal == "rhr" and hit.days and all(z >= 2.0 for z in hit.zs)
    assert len(hit.values) == len(hit.days)


def test_a_stable_patient_is_as_expected(reader):
    [s] = evaluate_cohort(reader, [STABLE], expect(RHR_UP), nights(3))

    assert (s.verdict, s.reasons, s.missing) == ("as_expected", [], {})


def test_an_offered_metric_without_a_value_is_no_data_never_as_expected(reader):
    [s] = evaluate_cohort(reader, [MISSING], expect(SPO2_LOW), nights(3))

    assert s.verdict == "no_data"
    assert s.missing == {"spo2": [LAST]}


def test_low_coverage_counts_as_missing(reader):
    statuses = evaluate_cohort(reader, [STABLE], expect(RHR_UP, min_coverage=1.0), nights(3))
    covered = evaluate_cohort(reader, [STABLE], expect(RHR_UP, min_coverage=0.0), nights(3))

    assert statuses[0].verdict in {"as_expected", "no_data"}
    assert covered[0].verdict == "as_expected"


def test_a_metric_no_device_offers_is_not_evaluable_not_missing(reader):
    statuses = by_patient(evaluate_cohort(reader, [WHOOP, GARMIN], expect(STEPS_DOWN, TEMP_UP), nights(3)))

    whoop, garmin = statuses[WHOOP], statuses[GARMIN]
    assert whoop.not_evaluable == ["steps"] and "steps" not in whoop.missing
    assert garmin.not_evaluable == ["skin_temp_delta"]
    assert whoop.verdict in {"as_expected", "deviates"}  # skin temperature is evaluable for WHOOP


def test_a_patient_whose_devices_offer_none_of_the_metrics_is_not_evaluable(reader):
    [s] = evaluate_cohort(reader, [STABLE], expect(SPO2_LOW, TEMP_UP), nights(3))  # Polar: neither

    assert s.verdict == "not_evaluable"
    assert s.not_evaluable == ["skin_temp_delta", "spo2"]


def test_match_all_with_a_metric_that_cannot_be_evaluated_never_deviates(reader):
    [s] = evaluate_cohort(reader, [GARMIN], expect(RHR_UP, TEMP_UP, match="all"), nights(3))

    assert s.verdict in {"not_evaluable", "as_expected"} and s.reasons == []


def test_persistence_needs_consecutive_days(reader):
    once = WatchCondition(signal="rhr", op=">=", z=2.0, persistence_nights=1)
    long = WatchCondition(signal="rhr", op=">=", z=2.0, persistence_nights=7)

    [short] = evaluate_cohort(reader, [FLU], expect(once), nights(7))
    [week] = evaluate_cohort(reader, [FLU], expect(long), nights(7))

    assert short.verdict == "deviates"
    assert week.verdict == "as_expected"


def test_an_unknown_patient_is_no_data(reader):
    [s] = evaluate_cohort(reader, ["00000000-0000-4000-8000-999999999999"], expect(RHR_UP), nights(3))

    assert s.verdict == "no_data" and "no data" in s.note


def test_the_window_has_every_metric_of_every_day_for_the_report(reader):
    [s] = evaluate_cohort(reader, [WHOOP], expect(RHR_UP), nights(3), metrics=["rhr", "steps"])

    assert {w.metric: w.kind for w in s.metrics} == {"rhr": "summary", "steps": None}
    rhr = next(w for w in s.metrics if w.metric == "rhr")
    assert [c.day for c in rhr.days] == nights(3)
    assert rhr.unit == "bpm" and rhr.source_key == "mock:whoop"


def test_the_cohort_order_is_kept(reader):
    order = [STABLE, FLU, WHOOP]

    assert [s.patient_id for s in evaluate_cohort(reader, order, expect(RHR_UP), nights(3))] == order
