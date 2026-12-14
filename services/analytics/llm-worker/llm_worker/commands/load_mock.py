import argparse
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import psycopg

from ..settings import Settings
from . import command


@command("load-mock", "fill the gold serving tables from the bundled mock scenarios (replaces their data)")
def load_mock(settings: Settings, args: list[str]) -> int:
    from ..mock.load import DAYS, SERIES_DAYS
    from ..mock.load import load_mock as load
    from ..mock.scenario import bundled, load_dir, shifted

    parser = argparse.ArgumentParser(prog="llm_worker load-mock")
    parser.add_argument("--days", type=int, default=DAYS, help="days of daily values, ending at the latest night")
    parser.add_argument("--series-days", type=int, default=SERIES_DAYS, help="of those, days with 5-minute buckets")
    parser.add_argument(
        "--end-night",
        type=_night,
        help="move every scenario date so the data ends on this night: YYYY-MM-DD or 'yesterday' (UTC)",
    )
    ns = parser.parse_args(args)

    from pathlib import Path

    scenarios = load_dir(Path(settings.scenarios_dir)) if settings.scenarios_dir else bundled()
    if ns.end_night:
        scenarios = shifted(scenarios, ns.end_night)
    with psycopg.connect(settings.dsn, autocommit=True) as conn:
        load(conn, scenarios, batch_id=f"mock-{uuid4().hex[:8]}", days=ns.days, series_days=ns.series_days)
    print(f"load-mock: {len(scenarios)} patients, {ns.days} days, {ns.series_days} with 5-minute buckets")
    return 0


def _night(value: str) -> date:
    if value == "yesterday":
        return datetime.now(UTC).date() - timedelta(days=1)
    return date.fromisoformat(value)
