"""Entry point: `python -m llm_worker <command> [args]`. Commands: llm_worker/commands/."""

import argparse
import logging
import sys

from .commands import COMMANDS
from .settings import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="llm_worker",
        epilog="; ".join(f"{c.name}: {c.help}" for c in sorted(COMMANDS.values(), key=lambda c: c.name)),
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("args", nargs=argparse.REMAINDER, help="arguments of the command")
    ns = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    return COMMANDS[ns.command].run(Settings(), ns.args)


if __name__ == "__main__":
    sys.exit(main())
