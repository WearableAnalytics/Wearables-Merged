"""One handler per catalog template, behind one registry, so a new template plugs in without touching the worker.

    @handles(catalog.SHIFT_REVIEW)
    class ShiftReview:
        def __init__(self, deps: Deps): ...
        def run(self, runs: list[TaskRun]) -> list[TaskOutcome]: ...

Name, triggers, priority and batch size come from the catalog (`handler.spec`), never from the handler.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from psycopg_pool import ConnectionPool

from ..ports import RuleSource, VitalsReader
from ..scheduler.repository import PgRuleSource
from ..settings import Settings
from ..testing.fakes import InMemoryRuleSource
from .catalog import CATALOG, TemplateSpec
from .model import TaskOutcome, TaskRun

if TYPE_CHECKING:
    from ..context import ContextReader
    from ..semantic import LotusModel

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Deps:
    vitals: VitalsReader  # the gold serving data, only through this port
    context: ContextReader  # documented context (notes, conditions) and display names
    rules: RuleSource  # watch rules (shift_review)
    light: LotusModel | None = None  # filters and drafts
    heavy: LotusModel | None = None  # explanations and summaries; None: the light model does both
    pool: ConnectionPool | None = None  # tasks.notifications (cooldown)
    clock: Callable[[], datetime] = field(default=_now)

    def model(self, tier: str | None) -> LotusModel:
        model = (self.heavy or self.light) if tier == "heavy" else self.light
        if model is None:
            raise RuntimeError("no language model configured")
        return model


class Handler(Protocol):
    spec: TemplateSpec

    def run(self, runs: list[TaskRun]) -> list[TaskOutcome]: ...


HANDLERS: dict[str, type] = {}


def handles(spec: TemplateSpec) -> Callable[[type], type]:
    def register(cls: type) -> type:
        if spec.name in HANDLERS:
            raise ValueError(f"template {spec.name!r} has two handlers")
        cls.spec = spec
        HANDLERS[spec.name] = cls
        return cls

    return register


def build_handlers(deps: Deps, templates: list[str] | None = None) -> dict[str, Handler]:
    """A handler for every catalog template (or only `templates`)."""
    from . import handlers  # noqa: F401  (registers the bundled templates)

    missing = set(CATALOG) - set(HANDLERS)
    if missing:
        raise LookupError(f"catalog templates without a handler: {sorted(missing)}")
    wanted = templates or list(CATALOG)
    return {name: HANDLERS[name](deps) for name in wanted}


def rule_source(settings: Settings, pool: ConnectionPool | None = None) -> RuleSource:
    """Where the worker reads watch rules: the file `WORKER_RULES_FILE` if set (no scheduler needed), otherwise the
    scheduler's tables; without either, none."""
    if settings.rules_file:
        return InMemoryRuleSource.from_yaml(settings.rules_file)
    if pool is not None:
        return PgRuleSource(pool)
    log.warning("WORKER_RULES_FILE is not set: no watch rules, every shift_review fails as an unknown rule")
    return InMemoryRuleSource()
