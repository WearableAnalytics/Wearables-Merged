"""Chat text -> a patient_explain request, by rules. The patient comes from the UI selection, never from the text."""

from datetime import date

import pytest

from llm_worker.tasks.router import READ_ONLY_NOTICE, RouteError, route

from .conftest import patient_id

P = patient_id(1)
LAST = date(2026, 3, 14)


def params(**kw):
    return route(submitted_by="doctor", **kw).request.params


def test_default_range_is_the_last_seven_nights_with_data():
    routed = route("How did they sleep?", patient_id=P, last_night=LAST, submitted_by="doctor")

    assert routed.request.template == "patient_explain" and routed.request.trigger == "chat"
    assert routed.request.params == {"patient_id": P, "start": "2026-03-08", "end": "2026-03-14"}
    assert routed.notice is None


@pytest.mark.parametrize(("text", "start"), [("the last 3 nights", "2026-03-12"), ("past two weeks", "2026-03-01")])
def test_the_text_may_set_the_number_of_nights(text, start):
    assert params(text=text, patient_id=P, last_night=LAST)["start"] == start


def test_a_range_from_the_form_wins_over_the_text():
    got = params(text="last 3 nights", patient_id=P, last_night=LAST, start=date(2026, 3, 1), end=date(2026, 3, 5))

    assert (got["start"], got["end"]) == ("2026-03-01", "2026-03-05")


def test_only_a_start_runs_seven_nights_from_it_up_to_the_last_night():
    assert params(text="q", patient_id=P, last_night=LAST, start=date(2026, 3, 12))["end"] == "2026-03-14"
    assert params(text="q", patient_id=P, last_night=LAST, start=date(2026, 3, 1))["end"] == "2026-03-07"


def test_the_text_never_selects_a_patient():
    other = patient_id(2)
    assert params(text=f"what about {other}?", patient_id=P, last_night=LAST)["patient_id"] == P
    with pytest.raises(RouteError, match="select a patient"):
        route(f"what about {other}?", patient_id=None, last_night=LAST, submitted_by="doctor")


def test_no_data_says_up_to_which_night():
    with pytest.raises(RouteError, match="no data"):
        route("q", patient_id=P, last_night=None, submitted_by="doctor")
    with pytest.raises(RouteError, match="2026-03-14"):
        route("q", patient_id=P, last_night=LAST, submitted_by="doctor", start=date(2026, 3, 15))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "every shift, watch cohort 3 for low SpO2",
        "watch her resting heart rate daily",
        "keep monitoring him",
        "alert me whenever SpO2 drops",
        "from now on check the nights",
    ],
)
def test_empty_or_standing_requests_are_refused(text):
    with pytest.raises(RouteError):
        route(text, patient_id=P, last_night=LAST, submitted_by="doctor")


@pytest.mark.parametrize(
    "text",
    [
        "Is the Apple Watch data reliable last week?",
        "Did the heart rate monitor show anything?",
        "What should we watch out for?",
        "What were her daily steps last week?",
    ],
)
def test_questions_that_only_mention_a_watch_or_monitor_are_answered(text):
    assert route(text, patient_id=P, last_night=LAST, submitted_by="doctor").request.template == "patient_explain"


def test_more_nights_than_allowed_are_shortened_with_a_notice():
    routed = route("the last 30 nights", patient_id=P, last_night=LAST, submitted_by="doctor")

    assert (routed.request.params["start"], routed.request.params["end"]) == ("2026-03-01", "2026-03-14")
    assert "14 nights" in routed.notice


def test_asking_for_an_action_says_chat_is_read_only():
    assert route("notify the ward", patient_id=P, last_night=LAST, submitted_by="doctor").notice == READ_ONLY_NOTICE
