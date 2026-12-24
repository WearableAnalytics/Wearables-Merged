"""Send requests on a schedule and time them.

With ``rate`` and ``speed`` the send times are fixed before the run, and latency counts from the planned
time. A slow platform therefore cannot slow the load down and hide its own delays (coordinated omission).
"""

import asyncio
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from random import Random

import aiohttp

from .operations import Request

MAX_IN_FLIGHT = 512
CUT_OFF = "time limit of the step"
type Turns = defaultdict[str, asyncio.Lock]


@dataclass(slots=True)
class Sample:
    operation: str
    planned: float  # wall-clock seconds
    started: float
    first_byte: float
    finished: float
    status: int  # 0 when the connection failed
    size: int
    error: str = ""
    body: bytes = b""
    index: int = 0  # position in the load's own sequence

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def latency(self) -> float:
        return self.finished - self.planned


def arrivals(rate: float, seconds: float, rng: Random) -> list[float]:
    """Random (Poisson) arrival times: independent users, with natural bursts."""
    times, at = [], rng.expovariate(rate)
    while at < seconds:
        times.append(at)
        at += rng.expovariate(rate)
    return times


async def send(
    session: aiohttp.ClientSession, operation: str, request: Request, planned: float, deadline: float | None = None
) -> Sample:
    """Send one request. It fails when it is still unanswered at ``deadline``."""
    started = first = time.time()
    status = size = 0
    body, error = b"", ""
    limit = asyncio.timeout(None if deadline is None else deadline - started)
    try:
        async with (
            limit,
            session.request(request.method, request.url, headers=dict(request.headers), data=request.body) as response,
        ):
            status, first = response.status, time.time()
            parts = []
            async for chunk in response.content.iter_any():
                size += len(chunk)
                if request.keep_body or status >= 400:
                    parts.append(chunk)
            body = b"".join(parts)
        if status >= 400:
            error = f"{status} {body[:200].decode(errors='replace')}"
        elif request.keep_body and b'"errors"' in body[:200]:
            error = f"GraphQL {body[:200].decode(errors='replace')}"
    except (aiohttp.ClientError, TimeoutError, OSError) as failure:
        error = CUT_OFF if limit.expired() else type(failure).__name__
    return Sample(operation, planned, started, first, time.time(), status, size, error, body)


async def _send_in_turn(
    session: aiohttp.ClientSession,
    operation: str,
    request: Request,
    planned: float,
    turns: Turns,
    deadline: float | None,
) -> Sample:
    if request.after is None:
        return await send(session, operation, request, planned, deadline)
    async with turns[request.after]:
        # A phone sends its next upload after the last one, so that wait is not the platform's latency.
        return await send(session, operation, request, max(planned, time.time()), deadline)


async def run_schedule(
    session: aiohttp.ClientSession,
    operation: str,
    requests: Callable[[int], Request],
    times: Sequence[float],
    begin: float,
    deadline: float | None = None,
) -> tuple[list[Sample], int]:
    """Send request ``k`` at ``begin + times[k]``. Return the samples and how many could not be sent.

    A request is given up when ``MAX_IN_FLIGHT`` earlier ones are still unanswered: by then the platform is
    far behind, and more open connections would only measure this process.
    """
    tasks: set[asyncio.Task[None]] = set()
    turns: Turns = defaultdict(asyncio.Lock)
    samples: list[Sample] = []
    dropped = 0

    async def one(index: int, request: Request, planned: float) -> None:
        sample = await _send_in_turn(session, operation, request, planned, turns, deadline)
        sample.index = index
        samples.append(sample)

    for index, offset in enumerate(times):
        planned = begin + offset
        await asyncio.sleep(max(0.0, planned - time.time()))
        request = requests(index)
        # Uploads that wait for their phone hold no connection, so they are never given up.
        if request.after is None and len(tasks) >= MAX_IN_FLIGHT:
            dropped += 1
            continue
        task = asyncio.create_task(one(index, request, planned))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    if tasks:
        await asyncio.gather(*tasks)
    return samples, dropped


async def run_clients(
    session: aiohttp.ClientSession,
    operation: str,
    requests: Iterator[Request],
    clients: int,
    begin: float,
    seconds: float,
    deadline: float | None = None,
) -> list[Sample]:
    """Let ``clients`` workers send one request after the other until the time or the requests run out."""
    samples: list[Sample] = []
    counter = iter(range(2**62))
    turns: Turns = defaultdict(asyncio.Lock)

    async def client() -> None:
        await asyncio.sleep(max(0.0, begin - time.time()))
        while (now := time.time()) < begin + seconds:
            index = next(counter)
            if (request := next(requests, None)) is None:
                return
            sample = await _send_in_turn(session, operation, request, now, turns, deadline)
            sample.index = index
            samples.append(sample)

    await asyncio.gather(*(client() for _ in range(clients)))
    return samples
