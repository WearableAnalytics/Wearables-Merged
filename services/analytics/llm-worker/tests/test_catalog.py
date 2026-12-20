"""The template catalog: who may submit a template, its priority, its params. Both the submitting side (chat,
scheduler) and the worker read it; neither defines templates on its own."""

from datetime import UTC, datetime

import pytest

from llm_worker.tasks import catalog
from llm_worker.tasks.catalog import InvalidParams, TaskRejected, TriggerNotAllowed, UnknownTemplate
from llm_worker.tasks.model import TaskRequest

from .conftest import patient_id

WEEK = {"patient_id": patient_id(1), "start": "2026-03-08", "end": "2026-03-14"}
SLOT = {"rule_id": 1, "version": 1, "slot_at": "2026-12-07T05:30:00+01:00"}


def request(template="patient_explain", params=None, trigger="chat") -> TaskRequest:
    return TaskRequest(
        template=template,
        params=WEEK if params is None else params,
        prompt="How was this patient?",
        trigger=trigger,
        submitted_by="doctor",
    )


def test_the_catalog_has_the_templates_of_this_release():
    assert set(catalog.CATALOG) == {"patient_explain", "shift_review"}


def test_template_properties():
    explain, review = catalog.get("patient_explain"), catalog.get("shift_review")

    assert (explain.triggers, explain.priority, explain.batch_size) == (frozenset({"chat"}), 10, 1)
    assert (review.triggers, review.priority, review.batch_size) == (frozenset({"schedule", "chat"}), 5, 1)


def test_an_unknown_template_is_rejected():
    with pytest.raises(UnknownTemplate, match="available: patient_explain, shift_review"):
        catalog.check(request(template="cohort_query"))


def test_a_template_cannot_be_started_by_a_trigger_it_does_not_allow():
    with pytest.raises(TriggerNotAllowed, match="only: chat"):
        catalog.check(request(trigger="schedule"))


def test_all_rejections_are_task_rejected():
    assert issubclass(UnknownTemplate, TaskRejected)
    assert issubclass(TriggerNotAllowed, TaskRejected)
    assert issubclass(InvalidParams, TaskRejected)


def test_check_returns_the_request_with_normalised_params():
    upper = WEEK | {"patient_id": patient_id(1).upper()}

    checked = catalog.check(request(params=upper))

    assert checked.params == WEEK


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-03-08", "end": "2026-03-14"},
        WEEK | {"patient_id": "P-001"},
        WEEK | {"start": "2026-03-15"},
        WEEK | {"start": "2026-02-01"},
        WEEK | {"since_days": 7},
    ],
    ids=["no patient", "not a uuid", "start after end", "more than 14 nights", "unknown field"],
)
def test_invalid_patient_explain_params_are_rejected(params):
    with pytest.raises(InvalidParams):
        catalog.check(request(params=params))


def test_fourteen_nights_are_allowed():
    catalog.check(request(params=WEEK | {"start": "2026-03-01"}))


def test_shift_review_params():
    checked = catalog.check(request("shift_review", SLOT, trigger="schedule"))

    assert checked.params == {"rule_id": 1, "version": 1, "slot_at": "2026-12-07T05:30:00+01:00"}


@pytest.mark.parametrize("params", [SLOT | {"slot_at": "2026-12-07T05:30:00"}, SLOT | {"rule_id": 0}])
def test_invalid_shift_review_params_are_rejected(params):
    with pytest.raises(InvalidParams):
        catalog.check(request("shift_review", params, trigger="schedule"))


@pytest.mark.parametrize(
    ("template", "trigger", "allowed"),
    [
        ("shift_review", "schedule", True),
        ("shift_review", "chat", False),  # "run now" from the page: a report, never a notification
        ("patient_explain", "chat", False),
        ("alert_triage", "schedule", False),  # not in the catalog
    ],
)
def test_only_a_scheduled_shift_review_may_notify(template, trigger, allowed):
    assert catalog.may_notify(template, trigger) is allowed


def test_params_models_are_the_ones_the_worker_reads():
    params = catalog.get("shift_review").parse({"rule_id": 1, "version": 2, "slot_at": "2026-12-07T05:30:00Z"})

    assert params.slot_at == datetime(2026, 12, 7, 5, 30, tzinfo=UTC)
