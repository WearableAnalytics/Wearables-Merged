"""Chat text -> a `patient_explain` request, by rules. No model: the routing is predictable and testable.

The patient is the one the clinician selected in the UI; the text is never parsed for a patient. The text may set the
number of nights ("last 3 nights"); a range picked in the form wins. The range is fixed to dates before the task is
queued, so the task reads the same data whenever it runs.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from .model import TaskRequest
from .params import MAX_NIGHTS

_DAYS = re.compile(r"\b(\d{1,3})\s*(?:days?|nights?)\b", re.IGNORECASE)
_WEEKS = re.compile(r"\b(\d|one|two)\s*weeks?\b", re.IGNORECASE)
_NUMBERS = {"one": 1, "two": 2}
# A standing request asks for something to repeat; "watch" or "monitor" alone is a device or a plain question.
_STANDING = re.compile(
    r"\b(?:every|each)\s+(?:shift|day|night|morning|evening|hour)s?\b"
    r"|\b(?:watch|monitor|check|track|review|report)\w*\b.*\b(?:daily|hourly)\b"
    r"|\bfrom\s+now\s+on\b|\bgoing\s+forward\b|\bwhenever\b"
    r"|\bkeep\s+(?:an\s+eye|watching|monitoring|checking|tracking)\b",
    re.IGNORECASE,
)
_ACTION = re.compile(r"\b(notify|notification|alert|page|send|inform|escalate)\b", re.IGNORECASE)

READ_ONLY_NOTICE = "Chat tasks are read-only: they never notify clinicians or change any alert."
DEFAULT_NIGHTS = 7


class RouteError(ValueError):
    pass


@dataclass(frozen=True)
class Routed:
    request: TaskRequest
    notice: str | None = None


def route(
    text: str,
    *,
    patient_id: str | None,
    last_night: date | None,
    submitted_by: str,
    start: date | None = None,
    end: date | None = None,
) -> Routed:
    """`last_night`: the patient's latest complete night (PatientLookup), None if there is no data."""
    text = text.strip()
    if not text:
        raise RouteError("empty question")
    if _STANDING.search(text):
        raise RouteError(
            "standing requests are not available in the chat yet: set up a watch rule on the scheduler page"
        )
    if not patient_id:
        raise RouteError("select a patient in the list first")
    if last_night is None:
        raise RouteError(f"no data for patient {patient_id} yet")

    nights, shortened = _nights(text)
    if start is None and end is None:
        end = last_night
    if start is None:
        start = end - timedelta(days=nights - 1)
    if end is None:
        end = min(start + timedelta(days=nights - 1), last_night)
    if start > last_night:
        raise RouteError(f"no data after {last_night.isoformat()}: that is the latest night with data")

    request = TaskRequest(
        template="patient_explain",
        params={"patient_id": patient_id, "start": start.isoformat(), "end": end.isoformat()},
        prompt=text,
        trigger="chat",
        submitted_by=submitted_by,
    )
    notices = [READ_ONLY_NOTICE] if _ACTION.search(text) else []
    if shortened:
        notices.append(f"A question covers at most {MAX_NIGHTS} nights: these are the last {MAX_NIGHTS}.")
    return Routed(request, " ".join(notices) or None)


def _nights(text: str) -> tuple[int, bool]:
    """Nights asked for in the text (default 7), capped at MAX_NIGHTS, and whether the cap shortened them."""
    if match := _DAYS.search(text):
        asked = max(1, int(match.group(1)))
    elif match := _WEEKS.search(text):
        n = match.group(1).lower()
        asked = (_NUMBERS.get(n) or int(n)) * 7
    else:
        asked = DEFAULT_NIGHTS
    return min(asked, MAX_NIGHTS), asked > MAX_NIGHTS
