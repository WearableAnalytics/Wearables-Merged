import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from random import Random
from typing import cast
from urllib.parse import parse_qs, urlsplit

import aiohttp
import jwt
import orjson
import pytest
from aiohttp import web

from wearables_bench import report
from wearables_bench.data import _template_upload, batches
from wearables_bench.engine import CUT_OFF, Sample, arrivals, run_clients, run_schedule
from wearables_bench.measure import parse_size
from wearables_bench.operations import OPERATIONS, SQL, UPLOAD, Access, Patient, Request, measurement, window
from wearables_bench.platform import ISSUER, SESSION_SECONDS, sign
from wearables_bench.run import Runner, count_types, problems, summarize
from wearables_bench.scenario import Load, Scenario, ScenarioError, Step, load_scenario, scenario_files, trial
from wearables_bench.stack import USERS_SQL, Stack, raise_memory

type Handler = Callable[[web.Request], Awaitable[web.Response]]
DAY = 86_400
PATIENT = Patient("p-1", "c-1", 1_000 * DAY, 1_030 * DAY, {"heart-rate": 90, "blood-oxygen": 10})
ACCESS = Access("http://web", "http://lord", "http://store/", {"Cookie": "jwt=x"}, {"X-Op": "y"}, {"X-User": "z"})


@pytest.mark.parametrize("path", scenario_files(), ids=lambda p: p.stem)
def test_bundled_scenarios_are_valid(path: Path) -> None:
    scenario = load_scenario(path.stem)
    assert scenario.description and scenario.steps


def test_smoke_scenario_covers_every_operation_of_main() -> None:
    used = {load.operation for step in load_scenario("smoke").steps for load in step.loads}
    assert used == {*OPERATIONS} - {"export_parquet"}


def _scenario(tmp_path: Path, step: str, data: str = '[[data]]\nprofile = "smoke"\n') -> Path:
    path = tmp_path / "own.toml"
    path.write_text(f'{data}[[step]]\nname = "s"\n{step}\n')
    return path


def test_sweeps_expand_to_one_step_per_amount(tmp_path: Path) -> None:
    loads = '{ operation = "page", rate = [1, 2], limit = 5 }, { operation = "latest", clients = 3 }'
    scenario = load_scenario(_scenario(tmp_path, f"load = [{loads}]"))
    assert [[load.label for load in step.loads] for step in scenario.steps] == [
        ["1/s", "3 clients"],
        ["2/s", "3 clients"],
    ]
    assert scenario.steps[0].loads[0].params["limit"] == 5
    assert scenario.steps[0].loads[0].params["measurement"] == "random"


@pytest.mark.parametrize(
    ("load", "message"),
    [
        ('{ operation = "nope", rate = 1 }', "unknown operation"),
        ('{ operation = "page" }', "exactly one of"),
        ('{ operation = "page", rate = 1, clients = 1 }', "exactly one of"),
        ('{ operation = "page", rate = 0 }', "positive"),
        ('{ operation = "page", rate = 1, limits = 5 }', "limits"),
        ('{ operation = "page", speed = 5 }', "speed"),
        ('{ operation = "upload", rate = 1 }', "data"),
        ('{ operation = "page", rate = [1, 2] }, { operation = "page", rate = [1, 2, 3] }', "same number"),
    ],
)
def test_scenario_errors(tmp_path: Path, load: str, message: str) -> None:
    with pytest.raises(ScenarioError, match=message):
        load_scenario(_scenario(tmp_path, f"load = [{load}]"))


def test_reads_need_data(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="stored data"):
        load_scenario(_scenario(tmp_path, 'load = [{ operation = "page", rate = 1 }]', data=""))


def test_windows_stay_inside_the_patients_data() -> None:
    assert window(PATIENT, Random(1), {"window_days": 7, "position": "latest"}) == (1_023 * DAY + 1, 1_030 * DAY + 1)
    for seed in range(50):
        start, end = window(PATIENT, Random(seed), {"window_days": 7, "position": "random"})
        assert end - start == 7 * DAY and start >= PATIENT.first and end <= PATIENT.last + 1
    # A range longer than the data still ends at the last reading.
    assert window(PATIENT, Random(1), {"window_days": 90, "position": "random"})[1] == PATIENT.last + 1


@pytest.mark.parametrize("name", [name for name in OPERATIONS if name != UPLOAD])
def test_operations_build_authorized_requests(name: str) -> None:
    build = OPERATIONS[name].build
    assert build is not None
    request = build(ACCESS, PATIENT, Random(1), OPERATIONS[name].params)
    assert {*request.headers} & {"Cookie", "X-Op", "X-User"}
    query = parse_qs(urlsplit(request.url).query)
    assert "" not in {value for values in query.values() for value in values}
    if name in ("export_csv", "extract"):
        assert query["patient_id"] == ["p-1"]
    if name == "sql":
        assert request.body == SQL["daily_mean"].encode()


def test_random_types_follow_the_number_of_readings() -> None:
    rng = Random(1)
    picked = [measurement(PATIENT, rng, {"measurement": "random"}) for _ in range(1000)]
    assert picked.count("heart-rate") == pytest.approx(900, abs=50) and {*picked} == {*PATIENT.measurements}
    assert measurement(PATIENT, rng, {"measurement": "all"}) is None
    assert measurement(PATIENT, rng, {"measurement": "steps"}) == "steps"


def test_cohort_exports_leave_the_patient_out() -> None:
    build = OPERATIONS["export_csv"].build
    assert build is not None
    request = build(ACCESS, PATIENT, Random(1), {**OPERATIONS["export_csv"].params, "scope": "all"})
    assert "patient_id" not in request.url


def test_tokens_are_signed() -> None:
    secret = "s" * 32
    claims = jwt.decode(sign({"sub": "x"}, secret), secret, algorithms=["HS256"], issuer=ISSUER)
    assert claims["sub"] == "x"
    assert claims["exp"] - claims["iat"] == SESSION_SECONDS


def test_template_upload_has_every_type_once() -> None:
    body = orjson.loads(_template_upload())
    types = [reading["type"] for items in body["measurements"].values() for reading in items]
    assert len(types) == len({*types}) == body["batchInfo"]["dataPointCount"] > 20


def test_arrivals_have_the_requested_rate_and_are_repeatable() -> None:
    times = arrivals(50, 100, Random(3))
    assert times == arrivals(50, 100, Random(3)) == sorted(times)
    assert len(times) == pytest.approx(5_000, rel=0.05)


async def _with_server[T](handler: Handler, use: Callable[[aiohttp.ClientSession, str], Awaitable[T]]) -> T:
    app = web.Application()
    app.router.add_route("*", "/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(sock_read=5)) as session:
            return await use(session, f"http://127.0.0.1:{port}/")
    finally:
        await runner.cleanup()


def test_waiting_behind_a_slow_answer_counts_as_latency() -> None:
    """The server answers one request at a time, so with fixed send times each one waits longer."""
    turn = asyncio.Lock()

    async def handler(_: web.Request) -> web.Response:
        async with turn:
            await asyncio.sleep(0.05)
        return web.Response(text="ok")

    async def use(session: aiohttp.ClientSession, url: str):
        return await run_schedule(session, "x", lambda _: Request(url), [0.0] * 6, time.time())

    samples, dropped = asyncio.run(_with_server(handler, use))
    latencies = sorted(sample.latency for sample in samples)
    assert dropped == 0 and all(sample.ok for sample in samples)
    assert latencies[-1] >= 0.3 > latencies[0]


def test_one_phone_sends_one_upload_at_a_time() -> None:
    active: dict[str, int] = {}

    async def handler(request: web.Request) -> web.Response:
        phone = request.headers["phone"]
        active[phone] = active.get(phone, 0) + 1
        overlapping = active[phone] > 1
        await asyncio.sleep(0.02)
        active[phone] -= 1
        return web.Response(status=500 if overlapping else 200)

    async def use(session: aiohttp.ClientSession, url: str):
        requests = [Request(url, headers={"phone": str(k % 2)}, after=str(k % 2)) for k in range(12)]
        planned, _ = await run_schedule(session, "x", requests.__getitem__, [0.0] * 12, time.time())
        return planned + await run_clients(session, "x", iter(requests), 6, time.time(), 5)

    samples = asyncio.run(_with_server(handler, use))
    assert len(samples) == 24 and all(sample.ok for sample in samples)
    # Waiting for the phone's own earlier uploads is not latency of the platform.
    assert max(sample.latency for sample in samples) < 0.1


def test_only_requests_that_hold_a_connection_are_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("wearables_bench.engine.MAX_IN_FLIGHT", 2)

    async def handler(_: web.Request) -> web.Response:
        await asyncio.sleep(0.02)
        return web.Response()

    async def use(session: aiohttp.ClientSession, url: str):
        reads = await run_schedule(session, "x", lambda _: Request(url), [0.0] * 6, time.time())
        uploads = await run_schedule(session, "x", lambda _: Request(url, after="phone"), [0.0] * 6, time.time())
        return reads, uploads

    (reads, given_up), (uploads, uploads_given_up) = asyncio.run(_with_server(handler, use))
    assert (len(reads), given_up) == (2, 4)
    assert (len(uploads), uploads_given_up) == (6, 0)


def test_errors_are_recorded() -> None:
    async def handler(_: web.Request) -> web.Response:
        return web.Response(text='{"data":null,"errors":[]}')

    async def use(session: aiohttp.ClientSession, url: str):
        requests = [Request(url, keep_body=True), Request("http://127.0.0.1:9/")]
        return await run_schedule(session, "x", requests.__getitem__, [0.0, 0.0], time.time())

    samples, _ = asyncio.run(_with_server(handler, use))
    assert {sample.status for sample in samples} == {0, 200}
    assert not any(sample.ok for sample in samples)


def _load(amount: float = 2.0) -> Load:
    return Load("page", "rate", amount, OPERATIONS["page"].params)


def _samples(latency: float, count: int = 20) -> list[Sample]:
    return [Sample("page", 100 + k / 2, 100 + k / 2, 100 + k / 2, 100 + k / 2 + latency, 200, 10) for k in range(count)]


def test_summary_leaves_the_warm_up_out() -> None:
    summary = summarize(_load(), _samples(0.1), 0, 105, 110)
    assert summary["requests"] == summary["ok"] == 10
    assert summary["latency_ms"]["p50"] == pytest.approx(100)
    assert summary["answered_per_second"] == pytest.approx(2)


def _result(latency: float, amount: float = 2.0) -> dict:
    load = summarize(_load(amount), _samples(latency), 0, 100, 110)
    step = {"name": "pages", "step": 0, "round": 0, "loads": [load], "containers": {}, "clickhouse": []}
    return {
        "format": 1,
        "scenario": {"name": "s", "description": "d", "source": ""},
        "platform": {"commit": "0123456789abcdef", "ref": "heads/x", "changed": False},
        "host": {"system": "Linux", "docker": "1", "docker_cpus": 4, "docker_memory": 8_000_000_000},
        "data": {"patients": 0, "load_seconds": 0, "tables": []},
        "started": "2026-01-01T00:00:00+00:00",
        "seed": 1,
        "repeat": 1,
        "steps": [step],
    }


def test_report_and_comparison() -> None:
    text = report.render(_result(0.1))
    assert "| pages | page | 2/s |" in text and "slower than the load" not in text
    assert "slower than the load" in report.render(_result(9.0))
    stored = _result(0.1)
    stored["data"]["measurements"] = count_types([PATIENT, PATIENT])
    assert "200 readings of 2 types" in report.render(stored)
    assert "| blood-oxygen | 20 | 10.0% | 2 |" in report.render(stored)
    text = report.compare(_result(0.1), _result(0.05))
    assert "100 → 50 (-50%)" in text
    assert "Fewer than three rounds" in text


def test_batches_keep_every_item() -> None:
    assert list(batches("abcde", [3, 3, 9, 1, 1], limit=5)) == [["a"], ["b"], ["c"], ["d", "e"]]


def test_memory_limit_of_the_platform_can_be_replaced() -> None:
    sql = (Path(__file__).resolve().parents[4] / USERS_SQL).read_text(encoding="utf-8")
    assert f"max_memory_usage_for_user = {24 * 2**30} CONST" in raise_memory(sql, 24)


def test_docker_sizes() -> None:
    assert parse_size("1.5GiB") == 1.5 * 2**30
    assert parse_size("12.5MB") == 12.5e6
    with pytest.raises(ValueError, match="size"):
        parse_size("--")


def test_requests_fail_at_the_time_limit() -> None:
    async def handler(_: web.Request) -> web.Response:
        await asyncio.sleep(2)
        return web.Response()

    async def use(session: aiohttp.ClientSession, url: str):
        begin = time.time()
        reads, _ = await run_schedule(session, "x", lambda _: Request(url), [0.0] * 3, begin, begin + 0.2)
        begin = time.time()
        uploads, _ = await run_schedule(
            session, "x", lambda _: Request(url, after="phone"), [0.0] * 3, begin, begin + 0.2
        )
        begin = time.time()
        clients = await run_clients(session, "x", iter([Request(url)] * 9), 2, begin, 0.1, begin + 0.2)
        assert time.time() - begin < 1
        return reads, uploads, clients

    outcomes = asyncio.run(_with_server(handler, use))
    assert [len(samples) for samples in outcomes] == [3, 3, 2]
    assert {sample.error for samples in outcomes for sample in samples} == {CUT_OFF}


def test_time_limit_leaves_room_for_the_step(tmp_path: Path) -> None:
    load = 'load = [{ operation = "page", rate = 1 }]'
    assert load_scenario(_scenario(tmp_path, f"seconds = 100\n{load}")).steps[0].time_limit > 180
    with pytest.raises(ScenarioError, match="time_limit"):
        load_scenario(_scenario(tmp_path, f"time_limit = 20\n{load}"))


@pytest.mark.parametrize("path", scenario_files(), ids=lambda p: p.stem)
def test_trial_covers_every_operation_in_little_time(path: Path) -> None:
    scenario = load_scenario(path.stem)
    short = trial(scenario)

    def covered(steps: tuple[Step, ...]) -> set[tuple[str, str]]:
        return {(step.name, load.operation) for step in steps for load in step.loads}

    assert covered(short.steps) == covered(scenario.steps)
    assert sum(step.warmup + step.seconds for step in short.steps) <= 60
    assert all((spec.personas or 0) <= 3 and (spec.days or 0) <= 7 for spec in short.data)


def test_trial_reports_what_did_not_work() -> None:
    result = _result(0.1)
    result["steps"][0]["containers"] = {"db-lord": {}}
    assert problems(result) == []
    load = result["steps"][0]["loads"][0]
    load |= {"requests": 0, "errors": {"500 broken": 2}}
    load["uploads"] = {"unfinished": 3, "accepted": 3, "readings_sent": 9, "readings_stored": 0}
    assert len(problems(result | {"stopped": "Stopped after 60 minutes"})) == 4


def test_run_stops_at_its_time_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeStack:
        stopped = 0

        def stop_queries(self) -> None:
            self.stopped += 1

    stack, out = FakeStack(), tmp_path / "out"
    runner = Runner(cast(Stack, stack), tmp_path, workers=1, seed=1, max_minutes=0.2 / 60, log=lambda _: None)
    scenario = Scenario("s", "", (), (Step("s", 0.1, 0, ()),))

    async def slow(_scenario: Scenario, _repeat: int, out: Path, result: dict) -> None:
        out.mkdir()
        result |= {"steps": ["first"]}
        await asyncio.sleep(5)

    monkeypatch.setattr(runner, "_run", slow)
    result = asyncio.run(runner.run(scenario, 1, out))
    assert result["steps"] == ["first"] and "Stopped" in result["stopped"] and stack.stopped == 1
    assert orjson.loads((out / "result.json").read_bytes()) == result
    with pytest.raises(ValueError, match="more than the limit"):
        asyncio.run(runner.run(scenario, 100, tmp_path / "other"))
