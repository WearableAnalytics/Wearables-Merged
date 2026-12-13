from types import SimpleNamespace

import pytest

import app.main as main_module


class _Repo:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    async def ready(self):
        self.calls += 1
        return self.answers.pop(0) if self.answers else False


@pytest.fixture
def sleeps(monkeypatch):
    """Replace the loop clock with one that only sleep() advances."""
    requested = []

    async def sleep(seconds):
        requested.append(seconds)

    loop = SimpleNamespace(time=lambda: sum(requested))
    monkeypatch.setattr(main_module, "asyncio", SimpleNamespace(get_running_loop=lambda: loop, sleep=sleep))
    return requested


@pytest.mark.asyncio
async def test_waits_until_clickhouse_answers(monkeypatch, sleeps):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 60)
    repo = _Repo([False, False, True])
    assert await main_module._wait_for_clickhouse(repo, interval_seconds=2)
    assert repo.calls == 3 and sleeps == [2, 2]


@pytest.mark.asyncio
async def test_gives_up_after_the_startup_wait(monkeypatch, sleeps):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 5)
    repo = _Repo([])
    assert not await main_module._wait_for_clickhouse(repo, interval_seconds=2)
    assert repo.calls == 3 and sleeps == [2, 2]


@pytest.mark.asyncio
async def test_no_wait_checks_once(monkeypatch, sleeps):
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_STARTUP_WAIT_SECONDS", 0)
    repo = _Repo([])
    assert not await main_module._wait_for_clickhouse(repo, interval_seconds=2)
    assert repo.calls == 1 and sleeps == []
