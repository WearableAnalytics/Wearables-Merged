"""Documented context (notes, medications, conditions) and display names, as the worker reads them. The PostgreSQL
reader and the in-memory one (from the mock scenarios) answer the same."""

from collections.abc import Iterator
from datetime import datetime

import pytest

from llm_worker.context import ContextReader, InMemoryContextReader, PgContextReader
from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled

SCENARIOS = {s.name: s.patient for s in bundled()}
LEAK = SCENARIOS["future_note_leak"].id  # note 601 on 03-08, note 602 written on 03-16 about 03-14
TRUNCATION = SCENARIOS["long_context_truncation"].id


@pytest.fixture(params=["memory", "pg"])
def reader(request) -> Iterator[ContextReader]:
    if request.param == "memory":
        yield InMemoryContextReader(bundled())
        return
    pool = request.getfixturevalue("pool")
    with pool.connection() as conn:
        load_mock(conn, bundled(), batch_id="context-test", days=7, series_days=1)
    yield PgContextReader(pool)


def test_it_is_a_context_reader(reader):
    assert isinstance(reader, ContextReader)


def test_entries_written_after_as_of_are_never_read(reader):
    before = reader.entries(LEAK, as_of=datetime(2026, 3, 15, 12, 0))
    after = reader.entries(LEAK, as_of=datetime(2026, 3, 17, 12, 0))

    assert [e.entry_id for e in before] == [601]
    assert [e.entry_id for e in after] == [601, 602]
    assert before[0].kind == "note" and "hike" in before[0].text


def test_only_the_latest_entries_are_returned_oldest_first(reader):
    entries = reader.entries(TRUNCATION, as_of=datetime(2026, 3, 15, 12, 0), limit=3)

    assert len(entries) == 3
    stamps = [e.ts for e in entries if e.ts is not None]
    assert stamps == sorted(stamps)


def test_an_unknown_patient_has_no_entries(reader):
    assert reader.entries("00000000-0000-4000-8000-999999999999", as_of=datetime(2026, 3, 15)) == []


def test_display_names_map_to_patient_ids(reader):
    names = reader.display_names()

    assert names["P-006"] == LEAK
    assert len(names) == len(SCENARIOS)
