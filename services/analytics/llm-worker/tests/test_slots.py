"""Shift slots: when the report for each shift is due (shift start minus lead), in the rule's time zone."""

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from llm_worker.scheduler.rule import Schedule
from llm_worker.scheduler.slots import latest_due_slot, next_slot, slot_times, slots_between

BERLIN = ZoneInfo("Europe/Berlin")
WARD = Schedule(timezone="Europe/Berlin", shifts=["06:00", "14:00", "22:00"], lead_minutes=30)


def local(*args) -> datetime:
    return datetime(*args, tzinfo=BERLIN)


def wall(slots: list[datetime], tz=BERLIN) -> list[str]:
    return [s.astimezone(tz).strftime("%m-%d %H:%M %Z") for s in slots]


def test_slots_are_the_shift_starts_minus_the_lead():
    assert slot_times(WARD) == [time(5, 30), time(13, 30), time(21, 30)]
    assert wall(slots_between(WARD, local(2026, 12, 7, 0, 0), local(2026, 12, 8, 0, 0))) == [
        "12-07 05:30 CET",
        "12-07 13:30 CET",
        "12-07 21:30 CET",
    ]


def test_slots_are_returned_in_utc():
    [slot] = slots_between(WARD, local(2026, 12, 7, 5, 0), local(2026, 12, 7, 6, 0))

    assert slot.tzinfo == UTC and slot == datetime(2026, 12, 7, 4, 30, tzinfo=UTC)


def test_a_lead_can_move_the_slot_to_the_previous_day():
    night = Schedule(timezone="Europe/Berlin", shifts=["00:15"], lead_minutes=30)

    assert slot_times(night) == [time(23, 45)]


def test_the_next_slot_after_the_last_one_of_the_day_is_tomorrow_morning():
    assert wall([next_slot(WARD, local(2026, 12, 7, 21, 40))]) == ["12-08 05:30 CET"]


def test_the_interval_is_open_at_the_start_and_closed_at_the_end():
    slots = slots_between(WARD, local(2026, 12, 7, 5, 30), local(2026, 12, 7, 13, 30))

    assert wall(slots) == ["12-07 13:30 CET"]


def test_daylight_saving_starts_every_shift_still_has_one_slot():
    slots = slots_between(WARD, local(2027, 3, 27, 0, 0), local(2027, 3, 30, 0, 0))

    assert wall(slots) == [
        "03-27 05:30 CET", "03-27 13:30 CET", "03-27 21:30 CET",
        "03-28 05:30 CEST", "03-28 13:30 CEST", "03-28 21:30 CEST",
        "03-29 05:30 CEST", "03-29 13:30 CEST", "03-29 21:30 CEST",
    ]  # fmt: skip


def test_a_slot_in_the_skipped_hour_happens_once_an_hour_later():
    early = Schedule(timezone="Europe/Berlin", shifts=["02:15"], lead_minutes=0)

    slots = slots_between(early, local(2027, 3, 27, 0, 0), local(2027, 3, 30, 0, 0))

    assert wall(slots) == ["03-27 02:15 CET", "03-28 03:15 CEST", "03-29 02:15 CEST"]


def test_daylight_saving_ends_no_slot_twice():
    early = Schedule(timezone="Europe/Berlin", shifts=["02:15"], lead_minutes=0)

    slots = slots_between(early, local(2027, 10, 30, 0, 0), local(2027, 11, 2, 0, 0))

    assert wall(slots) == ["10-30 02:15 CEST", "10-31 02:15 CEST", "11-01 02:15 CET"]
    assert len(slots_between(WARD, local(2027, 10, 30, 0, 0), local(2027, 11, 2, 0, 0))) == 9


def test_after_downtime_only_the_latest_missed_slot_is_due():
    slot = latest_due_slot(WARD, after=local(2026, 12, 7, 5, 30), now=local(2026, 12, 7, 23, 0))

    assert wall([slot]) == ["12-07 21:30 CET"]


def test_nothing_is_due_before_the_next_slot():
    assert latest_due_slot(WARD, after=local(2026, 12, 7, 5, 30), now=local(2026, 12, 7, 13, 29)) is None


def test_a_rule_activated_between_slots_waits_for_the_next_one():
    activated = local(2026, 12, 7, 10, 0)

    assert latest_due_slot(WARD, after=activated, now=local(2026, 12, 7, 10, 5)) is None
    assert wall([latest_due_slot(WARD, after=activated, now=local(2026, 12, 7, 13, 31))]) == ["12-07 13:30 CET"]


def test_a_long_downtime_is_still_one_slot():
    slot = latest_due_slot(WARD, after=local(2026, 11, 1, 0, 0), now=local(2026, 12, 7, 14, 0))

    assert wall([slot]) == ["12-07 13:30 CET"]


def test_each_rule_uses_its_own_time_zone():
    new_york = Schedule(timezone="America/New_York", shifts=["06:00"], lead_minutes=30)

    [slot] = slots_between(new_york, datetime(2026, 12, 7, tzinfo=UTC), datetime(2026, 12, 8, tzinfo=UTC))

    assert slot == datetime(2026, 12, 7, 10, 30, tzinfo=UTC)
