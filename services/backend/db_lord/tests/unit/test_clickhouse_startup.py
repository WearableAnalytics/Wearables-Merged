import pytest

import app.main as main_module


class _Repo:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    async def ready(self):
        self.calls += 1
        return self.answers.pop(0) if self.answers else False


@pytest.mark.asyncio
async def test_waits_until_clickhouse_answers(monkeypatch):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 1.0)
    repo = _Repo([False, False, True])
    assert await main_module._wait_for_clickhouse(repo, interval_seconds=0.01)
    assert repo.calls == 3


@pytest.mark.asyncio
async def test_gives_up_after_the_startup_wait(monkeypatch):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 0.05)
    repo = _Repo([])
    assert not await main_module._wait_for_clickhouse(repo, interval_seconds=0.01)
    assert 2 <= repo.calls <= 6


@pytest.mark.asyncio
async def test_no_wait_checks_once(monkeypatch):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 0)
    repo = _Repo([])
    assert not await main_module._wait_for_clickhouse(repo, interval_seconds=0.01)
    assert repo.calls == 1
