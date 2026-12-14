import signal
import threading

from ..settings import Settings
from . import command

MAX_BATCHES = 1000


def _pool(settings: Settings):
    from psycopg_pool import ConnectionPool

    return ConnectionPool(settings.dsn, min_size=1, max_size=4, kwargs={"autocommit": True}, open=True)


@command("run", "claim and run tasks until stopped (SIGTERM / Ctrl-C)")
def run(settings: Settings, args: list[str]) -> int:
    from ..worker import build_worker

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with _pool(settings) as pool:
        build_worker(settings, pool).run(stop)
    return 0


@command("once", "run every task that is due now, then exit")
def once(settings: Settings, args: list[str]) -> int:
    from ..worker import build_worker

    with _pool(settings) as pool:
        worker = build_worker(settings, pool)
        batches = 0
        while batches < MAX_BATCHES and worker.run_once():
            batches += 1
    print(f"once: {batches} batch(es)")
    return 0
