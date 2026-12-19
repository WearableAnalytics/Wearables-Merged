"""`python -m llm_worker <command>`. Each module in this package registers its commands:

    from . import command

    @command("migrate", "create or upgrade every schema")
    def migrate(settings: Settings, args: list[str]) -> int: ...

Every module here is imported on start, so adding a command never edits a shared file.
"""

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass

from ..settings import Settings

Run = Callable[[Settings, list[str]], int]


@dataclass(frozen=True)
class Command:
    name: str
    help: str
    run: Run


COMMANDS: dict[str, Command] = {}


def command(name: str, help: str) -> Callable[[Run], Run]:
    def register(run: Run) -> Run:
        if name in COMMANDS:
            raise ValueError(f"command {name!r} is registered twice")
        COMMANDS[name] = Command(name, help, run)
        return run

    return register


for _module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_module.name}")
