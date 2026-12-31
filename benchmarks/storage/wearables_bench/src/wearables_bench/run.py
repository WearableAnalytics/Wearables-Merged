"""Run a scenario against the local stack and collect its results."""

import asyncio
import os
import platform as host
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from random import Random
from typing import Any

import aiohttp
import numpy as np
import orjson
import pyarrow as pa
import pyarrow.parquet as pq

from .data import Sent, Uploads, bulk_load, prepare_uploads
from .engine import CUT_OFF, Sample, arrivals, run_clients, run_schedule
from .measure import ContainerSampler, clock_offset, landed, queries, query_memory, quiet, storage
from .operations import ALL_TYPES, OPERATIONS, RANDOM_TYPE, UPLOAD, Access, Patient, Request
from .platform import Platform, connect_store
from .scenario import Load, Scenario, Step
from .stack import Stack, read_env

FORMAT = 1
SETTLE_SECONDS = 60.0  # how long a step waits for its uploads after the last one was sent
PERCENTILES = (50, 90, 95, 99)


def percentiles(values: list[float]) -> dict[str, float]:
    """Milliseconds."""
    if not values:
        return {}
    points = np.percentile(values, PERCENTILES)
    named = {f"p{p}": round(float(v) * 1000, 1) for p, v in zip(PERCENTILES, points, strict=True)}
    return {**named, "max": round(max(values) * 1000, 1)}


def summarize(load: Load, samples: list[Sample], dropped: int, begin: float, end: float) -> dict[str, Any]:
    """Summarize the requests of one load that were planned between ``begin`` and ``end``.

    Uploads that had to wait for their phone's earlier uploads count too, even when they left after ``end``.
    """
    counted = [s for s in samples if begin <= s.planned and (s.planned < end or load.operation == UPLOAD)]
    good = [s for s in counted if s.ok]
    errors: dict[str, int] = {}
    for sample in counted:
        if not sample.ok:
            errors[sample.error[:160]] = errors.get(sample.error[:160], 0) + 1
    busy = max((s.finished for s in counted), default=end) - begin
    return {
        "operation": load.operation,
        "arrival": load.arrival,
        "amount": load.amount,
        "params": dict(load.params),
        "requests": len(counted),
        "ok": len(good),
        "errors": errors,
        "dropped": dropped,
        # What the load really sent: random arrivals differ from the configured rate in a short step.
        "offered_per_second": round(len(counted) / (end - begin), 2),
        "answered_per_second": round(len(good) / max(busy, end - begin), 2) if counted else 0.0,
        "latency_ms": percentiles([s.latency for s in good]),
        "first_byte_ms": percentiles([s.first_byte - s.planned for s in good]),
        # How late this process sent the requests. Large values mean that the load generator is the bottleneck.
        "send_delay_ms": percentiles([s.started - s.planned for s in counted]),
        "bytes_median": int(np.median([s.size for s in good])) if good else 0,
        "bytes_total": sum(s.size for s in counted),
    }


def summarize_uploads(
    uploads: Uploads, samples: list[Sample], states: dict[str, str], stored: dict[str, tuple[int, float]], offset: float
) -> dict[str, Any]:
    """Follow the accepted uploads of the whole step, including its warm-up, into ClickHouse."""
    accepted = {orjson.loads(s.body)["acceptanceId"]: s for s in samples if s.ok}
    done = {upload for upload, state in states.items() if state in Sent.FINAL}
    delays = [at - offset - accepted[upload].planned for upload, (_, at) in stored.items() if upload in done]
    last = max((at - offset for _, at in stored.values()), default=0.0)
    rows = sum(count for count, _ in stored.values())
    first = min((s.planned for s in accepted.values()), default=0.0)
    sent = [s.index for s in accepted.values()]
    return {
        "accepted": len(accepted),
        "readings_sent": int(uploads.readings[sent].sum()),
        "readings_stored": rows,
        "states": dict(Counter(states.values())),
        "unfinished": len(accepted) - len(done),
        "stored_per_second": round(rows / (last - first), 1) if rows else 0.0,
        # From the planned send time until the last new reading of a finished upload could be queried.
        "queryable_ms": percentiles(delays),
    }


def problems(result: dict[str, Any]) -> list[str]:
    """Reasons why a run did not measure what its scenario describes."""
    found = [result["stopped"]] if "stopped" in result else []
    for step in result["steps"]:
        if not step["containers"]:
            found.append(f"{step['name']}: the load on the containers was not measured")
        for load in step["loads"]:
            where = f"{step['name']}, {load['operation']}"
            if not load["requests"]:
                found.append(f"{where}: no request was sent in the measured time")
            found += [f"{where}: {count} failed with {error}" for error, count in load["errors"].items()]
            if load["dropped"]:
                found.append(f"{where}: {load['dropped']} requests were given up")
            if uploads := load.get("uploads"):
                # A backlog is a result, but without any finished upload there are no times to report.
                if uploads["accepted"] and uploads["unfinished"] == uploads["accepted"]:
                    found.append(
                        f"{where}: none of {uploads['accepted']} uploads finished within {SETTLE_SECONDS:g} s "
                        f"({uploads['readings_stored']} of {uploads['readings_sent']} readings stored)"
                    )
                elif uploads["accepted"] and not uploads["readings_stored"]:
                    found.append(f"{where}: no reading was stored")
    return found


class Runner:
    def __init__(
        self,
        stack: Stack,
        cache: Path,
        *,
        workers: int,
        seed: int,
        max_minutes: float,
        log: Callable[[str], None],
    ) -> None:
        self.stack, self.cache, self.workers, self.seed, self.log = stack, cache, workers, seed, log
        self.max_minutes = max_minutes

    async def run(self, scenario: Scenario, repeat: int, out: Path) -> dict[str, Any]:
        """Run every step ``repeat`` times on an emptied store and write the results to ``out``.

        After ``max_minutes`` the run stops and keeps the steps that it has finished.
        """
        shortest = repeat * sum(step.warmup + step.seconds for step in scenario.steps) / 60
        if shortest >= self.max_minutes:
            raise ValueError(
                f"The steps alone take {shortest:.0f} minutes, more than the limit of {self.max_minutes:g}"
            )
        result: dict[str, Any] = {}
        limit = asyncio.timeout(self.max_minutes * 60)
        try:
            async with limit:
                await self._run(scenario, repeat, out, result)
        except TimeoutError:
            if not limit.expired():
                raise
            self.stack.stop_queries()
            if not result:
                raise TimeoutError(f"Loading the data took longer than {self.max_minutes:g} minutes") from None
            result["stopped"] = f"Stopped after {self.max_minutes:g} minutes; the remaining steps are missing"
            self.log(result["stopped"])
            _write_result(out, result)
        return result

    async def _run(self, scenario: Scenario, repeat: int, out: Path, result: dict[str, Any]) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=120)
        # The services close idle connections after five seconds; reusing one at that moment would fail.
        connector = aiohttp.TCPConnector(limit=0, keepalive_timeout=3)
        env = read_env(self.stack.env_file)
        async with (
            aiohttp.ClientSession(timeout=timeout, connector=connector) as session,
            await connect_store(env) as store,
        ):
            target = Platform(session, store, env)
            access = await target.access()
            started = datetime.now(UTC)
            self.log("Emptying the store")
            self.stack.reset()
            patients: list[Patient] = []
            loading = time.perf_counter()
            if scenario.data:
                self.log("Loading data")
                patients = await bulk_load(target, scenario.data, scenario.merged, self.cache, self.workers)
            loading = time.perf_counter() - loading
            await quiet(target)
            result |= {
                "format": FORMAT,
                "scenario": {"name": scenario.name, "description": scenario.description, "source": scenario.source},
                "started": started.isoformat(timespec="seconds"),
                "seed": self.seed,
                "repeat": repeat,
                "platform": self.stack.describe() | {"query_memory": await query_memory(target)},
                "host": describe_host(),
                "data": {
                    "patients": len(patients),
                    "load_seconds": round(loading, 1),
                    "tables": await storage(target),
                    "measurements": count_types(patients),
                },
                "steps": [],
            }
            out.mkdir(parents=True)
            _write_result(out, result)
            for round_number in range(repeat):
                for number, step in enumerate(scenario.steps):
                    await quiet(target)
                    self.log(f"[{round_number + 1}/{repeat}] {step.name}: {describe_loads(step)}")
                    entry, samples = await self._step(target, access, patients, step, f"{round_number}/{number}")
                    entry |= {"round": round_number, "step": number}
                    result["steps"].append(entry)
                    _write_requests(out / f"requests-{round_number}-{number:02d}.parquet", samples)
                    # Written after every step, so an interrupted run keeps what it measured.
                    _write_result(out, result)
            result["tables_after"] = await storage(target)
            _write_result(out, result)

    async def _step(
        self, target: Platform, access: Access, patients: list[Patient], step: Step, label: str
    ) -> tuple[dict[str, Any], list[Sample]]:
        total = step.warmup + step.seconds
        feeds: dict[int, Uploads] = {}
        for k, load in enumerate(step.loads):
            if load.data is not None:
                count = None if load.arrival != "rate" else int(load.amount * total * 1.5) + 10
                name = f"upload/{label}/{k}"
                feeds[k] = await prepare_uploads(target, load.data, name, count, self.cache, self.workers)
        offset = await clock_offset(target)
        begin = time.time() + 0.5
        async with ContainerSampler(self.stack.containers()) as containers:
            runs = [
                self._load(
                    target, access, patients, load, feeds.get(k), Random(f"{self.seed}/{label}/{k}"), begin, step
                )
                for k, load in enumerate(step.loads)
            ]
            outcomes = await asyncio.gather(*runs)
            finished = time.time()
            if any(sample.error == CUT_OFF for samples, _ in outcomes for sample in samples):
                self.log(f"{step.name}: reached its time limit of {step.time_limit:g} s")
                self.stack.stop_queries()
            settled = {}
            for k, uploads in feeds.items():
                samples = outcomes[k][0]
                headers = {
                    orjson.loads(s.body)["acceptanceId"]: uploads.requests[s.index].headers for s in samples if s.ok
                }
                settled[k] = await Sent(headers).settle(target, timeout=SETTLE_SECONDS)
        loads = []
        for k, (load, (samples, dropped)) in enumerate(zip(step.loads, outcomes, strict=True)):
            summary = summarize(load, samples, dropped, begin + step.warmup, begin + total)
            if (uploads := feeds.get(k)) is not None:
                stored = await landed(target, uploads.patients)
                summary["data"] = asdict(load.data) if load.data else None
                summary["ran_out"] = len(samples) + dropped >= len(uploads.requests)
                summary["uploads"] = summarize_uploads(uploads, samples, settled[k], stored, offset)
            loads.append(summary)
        if feeds:
            # Whatever is still queued would slow down the next step.
            self.stack.reset_uploads()
        entry = {
            "name": step.name,
            "seconds": step.seconds,
            "warmup": step.warmup,
            "loads": loads,
            "containers": containers.summary(),
            "clickhouse": await queries(target, begin, finished, offset),
        }
        return entry, [sample for samples, _ in outcomes for sample in samples]

    async def _load(
        self,
        target: Platform,
        access: Access,
        patients: list[Patient],
        load: Load,
        uploads: Uploads | None,
        rng: Random,
        begin: float,
        step: Step,
    ) -> tuple[list[Sample], int]:
        session, operation = target.session, load.operation
        seconds, deadline = step.warmup + step.seconds, begin + step.time_limit
        if load.arrival == "clients":
            requests = iter(uploads.requests) if uploads else self._requests(access, patients, load, rng)
            return await run_clients(session, operation, requests, int(load.amount), begin, seconds, deadline), 0
        if load.arrival == "speed" and uploads:
            due = (uploads.sync_time - uploads.sync_time[0]) / load.amount if len(uploads.sync_time) else np.zeros(0)
            times = [float(at) for at in due if at < seconds]
        else:
            times = arrivals(load.amount, seconds, rng)
        if uploads:
            times = times[: len(uploads.requests)]
            return await run_schedule(session, operation, uploads.requests.__getitem__, times, begin, deadline)
        source = self._requests(access, patients, load, rng)
        planned = [next(source) for _ in times]
        return await run_schedule(session, operation, planned.__getitem__, times, begin, deadline)

    def _requests(self, access: Access, patients: list[Patient], load: Load, rng: Random) -> Iterator[Request]:
        build = OPERATIONS[load.operation].build
        assert build is not None and load.operation != UPLOAD
        if (measurement := load.params.get("measurement", ALL_TYPES)) not in (ALL_TYPES, RANDOM_TYPE):
            patients = [patient for patient in patients if measurement in patient.measurements]
            if not patients:
                raise ValueError(f"{load.operation}: no stored patient has {measurement!r}")
        while True:
            yield build(access, rng.choice(patients), rng, load.params)


def count_types(patients: list[Patient]) -> list[dict[str, Any]]:
    """Stored readings and patients per measurement type, the most frequent type first."""
    readings: Counter[str] = Counter()
    owners: Counter[str] = Counter()
    for patient in patients:
        readings.update(patient.measurements)
        owners.update(patient.measurements.keys())
    return [
        {"measurement": name, "readings": count, "patients": owners[name]} for name, count in readings.most_common()
    ]


def describe_loads(step: Step) -> str:
    return " + ".join(f"{load.operation} {load.label}" for load in step.loads)


def describe_host() -> dict[str, Any]:
    docker = subprocess.run(
        ["docker", "info", "--format", "{{.ServerVersion}} {{.NCPU}} {{.MemTotal}}"], capture_output=True, text=True
    ).stdout.split()
    return {
        "system": f"{host.system()} {host.release()}",
        "cpus": os.cpu_count(),
        "docker": docker[0] if docker else "",
        "docker_cpus": int(docker[1]) if docker else None,
        "docker_memory": int(docker[2]) if docker else None,
        "python": host.python_version(),
    }


def _write_result(out: Path, result: dict[str, Any]) -> None:
    (out / "result.json").write_bytes(orjson.dumps(result, option=orjson.OPT_INDENT_2))


def _write_requests(path: Path, samples: list[Sample]) -> None:
    names = ("operation", "planned", "started", "first_byte", "finished", "status", "size", "error")
    table = pa.table({name: [getattr(sample, name) for sample in samples] for name in names})
    pq.write_table(table, path, compression="zstd")
