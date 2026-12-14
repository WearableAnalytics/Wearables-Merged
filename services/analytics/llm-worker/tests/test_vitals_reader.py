"""The serving data is read through `VitalsReader`; the PostgreSQL reader and the in-memory one pass the same
contract, so a schema change only touches sql/20_vitals.sql, vitals/pg.py and the writers (gold job, load-mock)."""

import pytest

from llm_worker.mock.load import load_mock
from llm_worker.ports import VitalsReader
from llm_worker.testing.contracts import VitalsReaderContract
from llm_worker.testing.fakes import InMemoryVitalsReader
from llm_worker.vitals.pg import PgVitalsReader


class TestInMemoryVitalsReader(VitalsReaderContract):
    @pytest.fixture
    def builder(self):
        return InMemoryVitalsReader()


class PgBuilder:
    def __init__(self, pool):
        self.source = PgVitalsReader(pool)
        self.pool = pool

    def load(self, scenarios, days, series_days):
        with self.pool.connection() as conn:
            load_mock(conn, scenarios, batch_id="contract", days=days, series_days=series_days)


@pytest.mark.integration
class TestPgVitalsReader(VitalsReaderContract):
    @pytest.fixture
    def builder(self, pool):
        return PgBuilder(pool)


def test_both_are_vitals_readers(pool):
    assert isinstance(InMemoryVitalsReader(), VitalsReader)
    assert isinstance(PgVitalsReader(pool), VitalsReader)
