"""Command line of the platform benchmarks.

wearables-bench up
wearables-bench run reads --trial
wearables-bench run reads --repeat 3
wearables-bench compare .local/results/A .local/results/B
wearables-bench down
"""

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

LOCAL = Path(".local")


def _log(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {message}", file=sys.stderr, flush=True)


def _up(args: argparse.Namespace) -> int:
    from .stack import Stack

    Stack(args.repo, args.env_file).up(build=not args.no_build, query_memory=args.query_memory)
    return 0


def _down(args: argparse.Namespace) -> int:
    from .stack import Stack

    Stack(args.repo, args.env_file).down()
    return 0


def _list(args: argparse.Namespace) -> int:
    from .operations import OPERATIONS
    from .scenario import load_scenario, scenario_files

    print("Scenarios")
    for path in scenario_files():
        print(f"  {path.stem:<16}{load_scenario(path.stem).description}")
    print("Operations")
    for name, operation in OPERATIONS.items():
        settings = ", ".join(f"{key}={value!r}" for key, value in operation.params.items())
        print(f"  {name:<16}{operation.description}{f' ({settings})' if settings else ''}")
    return 0


def _run(args: argparse.Namespace) -> int:
    from .report import render
    from .run import Runner, problems
    from .scenario import load_scenario, trial
    from .stack import Stack

    scenario = load_scenario(args.scenario)
    if args.trial:
        scenario = trial(scenario)
    stack = Stack(args.repo, args.env_file)
    if not stack.env_file.exists() or not stack.containers():
        raise SystemExit("The benchmark stack is not running; start it with: wearables-bench up")
    out = args.out or LOCAL / "results" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{scenario.name}"
    if out.exists():
        raise SystemExit(f"{out} exists")
    runner = Runner(stack, args.cache, workers=args.workers, seed=args.seed, max_minutes=args.max_minutes, log=_log)
    result = asyncio.run(runner.run(scenario, args.repeat, out))
    report = render(result)
    (out / "report.md").write_text(report, encoding="utf-8", newline="\n")
    print(report)
    _log(f"Results: {out}")
    found = problems(result)
    if args.trial:
        _log("\n  ".join(["The trial found problems:", *found]) if found else "The trial found no problems")
        return int(bool(found))
    return int("stopped" in result)


def _report(args: argparse.Namespace) -> int:
    from .report import read_result, render

    print(render(read_result(args.result)))
    return 0


def _compare(args: argparse.Namespace) -> int:
    from .report import compare, read_result

    print(compare(read_result(args.before), read_result(args.after)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wearables-bench", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    stack = argparse.ArgumentParser(add_help=False)
    repo = Path(__file__).resolve().parents[5]
    stack.add_argument("--repo", type=Path, default=repo, help="checkout of the platform version to test")
    stack.add_argument("--env-file", type=Path, default=LOCAL / "stack.env", help="generated credentials")

    up = sub.add_parser("up", parents=[stack], help="build and start the local stack")
    up.add_argument("--no-build", action="store_true", help="use the images of the last build")
    up.add_argument(
        "--query-memory",
        type=float,
        metavar="GB",
        help="memory that all ClickHouse queries of the services may use together (default: the platform's own limit)",
    )
    up.set_defaults(func=_up)
    down = sub.add_parser("down", parents=[stack], help="remove the stack with its data and images")
    down.set_defaults(func=_down)
    listing = sub.add_parser("list", help="list scenarios and operations")
    listing.set_defaults(func=_list)

    run = sub.add_parser("run", parents=[stack], help="empty the stack's store, load data and run a scenario")
    run.add_argument("scenario", help="bundled scenario or a TOML file")
    run.add_argument(
        "--trial", action="store_true", help="run every step for a few seconds with little data and check that it works"
    )
    run.add_argument(
        "--max-minutes", type=float, default=60, help="stop the run after this time and keep what it measured"
    )
    run.add_argument("--repeat", type=int, default=1, help="rounds of all steps; use 3 or more to compare versions")
    run.add_argument("--seed", type=int, default=1, help="seed of arrival times and patient choice")
    run.add_argument(
        "--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2), help="data generation processes"
    )
    run.add_argument("--cache", type=Path, default=LOCAL / "data", help="generated datasets")
    run.add_argument("--out", type=Path, help="result folder")
    run.set_defaults(func=_run)

    report = sub.add_parser("report", help="print the report of a run")
    report.add_argument("result", type=Path)
    report.set_defaults(func=_report)
    comparison = sub.add_parser("compare", help="compare two runs of a scenario")
    comparison.add_argument("before", type=Path)
    comparison.add_argument("after", type=Path)
    comparison.set_defaults(func=_compare)
    args = parser.parse_args(argv)
    return int(args.func(args))
