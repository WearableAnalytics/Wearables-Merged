"""Shared by the templates that call a model: no patient identifier in a prompt, and checked citations."""

import re
from collections.abc import Mapping

CITED = re.compile(r"\b(?:[ds]\d+:[a-z_0-9]+|c:\d+)\b")
_PATIENT_ID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"  # db_lord patient id (UUID)
    r"|\bP-\d{3}\b",  # the mock label form, also when typed for an unknown patient
    re.IGNORECASE,
)


def citations(text: str | None, known: set[str] | frozenset[str]) -> tuple[list[str], list[str]]:
    """(valid, invalid) evidence ids cited in a model answer, in order of appearance."""
    cited = list(dict.fromkeys(CITED.findall(text or "")))
    return [i for i in cited if i in known], [i for i in cited if i not in known]


def redact_ids(text: str, subject: str | None = None, names: Mapping[str, str] | None = None) -> str:
    """No patient identifier typed into a question reaches the model: ids, mock labels and display names
    (`names`: display name -> patient_id). The subject becomes 'this patient', anyone else 'another patient'.
    Names match whole words, case-insensitively; longer names first."""
    by_name = {n.casefold(): pid for n, pid in (names or {}).items() if n.strip()}

    def replace(pid: str | None) -> str:
        return "this patient" if subject and pid and pid.casefold() == subject.casefold() else "another patient"

    if by_name:
        alternatives = "|".join(re.escape(n) for n in sorted(by_name, key=len, reverse=True))
        pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)
        text = pattern.sub(lambda m: replace(by_name[m.group(0).casefold()]), text)
    return _PATIENT_ID.sub(lambda m: replace(m.group(0)), text)
