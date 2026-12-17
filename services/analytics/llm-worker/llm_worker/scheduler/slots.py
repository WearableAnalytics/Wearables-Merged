"""Shift slots: the moments a rule's shift report is due (each shift start minus the lead), in the rule's time zone.

Computed from wall-clock times with zoneinfo, once per local day and slot time, so daylight saving never adds or
drops a slot: a slot in the skipped spring hour happens an hour later; a slot in the repeated autumn hour happens once
(the first time). All returned datetimes are UTC.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .rule import Schedule

_SEARCH = timedelta(days=2)  # every schedule has at least one slot a day


def slot_times(schedule: Schedule) -> list[time]:
    """Local wall-clock times of the slots, earliest first."""
    out = set()
    for shift in schedule.shifts:
        hours, minutes = map(int, shift.split(":"))
        start = datetime.combine(date(2000, 1, 2), time(hours, minutes))
        out.add((start - timedelta(minutes=schedule.lead_minutes)).time())
    return sorted(out)


def slots_between(schedule: Schedule, start: datetime, end: datetime) -> list[datetime]:
    """Slots in (start, end], in UTC, oldest first."""
    tz = ZoneInfo(schedule.timezone)
    times = slot_times(schedule)
    first, last = start.astimezone(tz).date() - timedelta(days=1), end.astimezone(tz).date() + timedelta(days=1)
    slots = set()
    day = first
    while day <= last:
        for t in times:
            # fold=0: a nonexistent time resolves with the offset before the change (an hour later in wall time),
            # an ambiguous one to its first occurrence
            slot = datetime.combine(day, t, tzinfo=tz).astimezone(UTC)
            if start < slot <= end:
                slots.add(slot)
        day += timedelta(days=1)
    return sorted(slots)


def next_slot(schedule: Schedule, after: datetime) -> datetime:
    """The first slot strictly after `after`."""
    return slots_between(schedule, after, after + _SEARCH)[0]


def latest_due_slot(schedule: Schedule, after: datetime, now: datetime) -> datetime | None:
    """The latest slot in (after, now], or None. After downtime the missed slots before it are skipped on purpose:
    a shift report for a shift already over helps no one."""
    slots = slots_between(schedule, max(after, now - _SEARCH), now)
    return slots[-1] if slots else None
