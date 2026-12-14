import argparse
import logging
from datetime import UTC, datetime

from ..settings import Settings
from . import command

log = logging.getLogger(__name__)


def _aware(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{value!r} has no time zone, e.g. 2026-12-09T05:31:00+00:00")
    return at


@command(
    "scheduler", "rules API and page plus the tick that queues shift reviews; `scheduler tick [--at ISO]` ticks once"
)
def scheduler(settings: Settings, args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="llm_worker scheduler")
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("serve", help="API, page and background tick (the default)")
    once = sub.add_parser("tick", help="one tick and exit (for tests and manual runs)")
    once.add_argument("--at", type=_aware, default=None, help="pretend it is this time (aware ISO 8601)")
    ns = parser.parse_args(args)

    import psycopg

    from ..scheduler.tick import tick

    if ns.action == "tick":
        with psycopg.connect(settings.dsn, autocommit=True) as conn:
            result = tick(conn, ns.at or datetime.now(UTC))
        print(
            f"tick at {result.started_at.isoformat()}: leader {result.locked}, rules {result.rules}, "
            f"enqueued {len(result.enqueued)}, superseded {result.superseded}, failed {len(result.failed)}"
        )
        return 1 if result.failed else 0
    return _serve(settings)


def _serve(settings: Settings) -> int:
    import uvicorn
    from psycopg_pool import ConnectionPool

    from ..scheduler.api import create_scheduler_app
    from ..scheduler.tick import build_scheduler, tick
    from ..vitals.pg import PgVitalsReader

    with ConnectionPool(settings.dsn, kwargs={"autocommit": True}) as pool:

        def job() -> None:
            with pool.connection() as conn:
                result = tick(conn, datetime.now(UTC))
            if result.enqueued or result.failed:
                log.info(
                    "tick: enqueued %s, superseded %s, failed %s", result.enqueued, result.superseded, result.failed
                )

        ticker = build_scheduler(job, interval_seconds=settings.tick_seconds)
        ticker.start()
        try:
            app = create_scheduler_app(pool, PgVitalsReader(pool))
            uvicorn.run(app, host=settings.scheduler_host, port=settings.scheduler_port)
        finally:
            ticker.shutdown(wait=False)
    return 0
