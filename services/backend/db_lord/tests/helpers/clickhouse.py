"""Stand-in for the ClickHouse Connect client in unit tests."""

from contextlib import asynccontextmanager


class FakeClickHouseClient:
    """Subclasses override `rows` for normal queries and `lines` for streamed ones."""

    async def get(self):
        return self

    def rows(self, sql, params):
        return []

    def lines(self, sql, params):
        return []

    async def query(self, sql, params, transport_settings):
        return FakeResult(self.rows(sql, params))

    async def raw_stream(self, sql, params, settings, transport_settings):
        return streamed(self.lines(sql, params))


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def named_results(self):
        return iter(self.rows)


@asynccontextmanager
async def streamed(chunks):
    async def send():
        for chunk in chunks:
            yield chunk

    yield send()
