"""The worker loop: claim the most urgent tasks, run them with the handler of their template, write the results.

The connection goes back to the pool while a handler runs (a model call can take minutes); results are written with
a new one. Notifications are written in the same transaction as the result, and only when the catalog lets the
task notify (`catalog.may_notify`), whatever the handler returned. They are delivered after the commit.
"""

import logging
import threading
from collections.abc import Mapping

from psycopg_pool import ConnectionPool

from .notify import Notifier
from .settings import Settings
from .tasks import catalog, repository
from .tasks.model import Notification, TaskOutcome, TaskRun
from .tasks.registry import Handler

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, pool: ConnectionPool, handlers: Mapping[str, Handler], notifier: Notifier, settings: Settings):
        self.pool = pool
        self.handlers = dict(handlers)
        self.notifier = notifier
        self.settings = settings

    def run(self, stop: threading.Event) -> None:
        log.info("worker %s started (templates: %s)", self.settings.id, self.settings.template_list or "all")
        while not stop.is_set():
            try:
                busy = self.run_once()
            except Exception:
                log.exception("poll failed, retrying in %.1fs", self.settings.poll_interval_seconds)
                busy = False
            if not busy:
                stop.wait(self.settings.poll_interval_seconds)
        log.info("worker %s stopped", self.settings.id)

    def run_once(self) -> bool:
        """Claim and run one batch. False if nothing was due."""
        s = self.settings
        with self.pool.connection() as conn:
            runs = repository.claim(conn, s.id, s.lease_seconds, self._batch_size, templates=s.template_list)
        if not runs:
            return False
        template = runs[0].template
        log.info("claimed %d %s task(s): %s", len(runs), template, [r.task_id for r in runs])

        crashed = [r for r in runs if r.attempts > s.max_attempts]
        runnable = [r for r in runs if r.attempts <= s.max_attempts]
        for run in crashed:
            self._fail(run, "the lease expired too many times; the worker probably crashed", final=True)

        handler = self.handlers.get(template)
        if handler is None:
            for run in runnable:
                self._fail(run, f"no handler for template {template!r}", final=True)
            return True
        if not runnable:
            return True

        try:
            outcomes = handler.run(runnable)
            if len(outcomes) != len(runnable):
                raise RuntimeError(f"{template} returned {len(outcomes)} outcomes for {len(runnable)} tasks")
        except Exception as exc:  # e.g. the model is down: the whole batch is retried with backoff
            log.exception("%s batch %s failed", template, [r.task_id for r in runnable])
            for run in runnable:
                self._fail(run, f"{type(exc).__name__}: {exc}")
            return True

        sent = self._write(runnable, outcomes)
        for run, notification in sent:  # after the commit
            self.notifier.notify(run, notification)
        return True

    def _write(self, runs: list[TaskRun], outcomes: list[TaskOutcome]) -> list[tuple[TaskRun, Notification]]:
        s, sent = self.settings, []
        with self.pool.connection() as conn:
            for run, outcome in zip(runs, outcomes, strict=True):
                if outcome.error is not None:
                    self._fail(run, outcome.error, final=outcome.final, conn=conn)
                elif outcome.retry_after_seconds is not None:
                    repository.defer(conn, run, s.id, outcome.retry_after_seconds)
                    log.info("task %s not ready, back in %.0fs", run.task_id, outcome.retry_after_seconds)
                else:
                    allowed = list(outcome.notifications) if catalog.may_notify(run.template, run.trigger) else []
                    if repository.finish(conn, run, s.id, outcome, allowed):
                        log.info("finished task %s (%s)", run.task_id, run.template)
                        sent += [(run, n) for n in allowed]
                    else:
                        log.warning("lost the lease on task %s; someone else will finish it", run.task_id)
        return sent

    def _batch_size(self, template: str) -> int:
        handler = self.handlers.get(template)
        return min(handler.spec.batch_size, self.settings.batch_size) if handler else 1

    def _fail(self, run: TaskRun, error: str, final: bool = False, conn=None) -> None:
        s = self.settings
        max_attempts = run.attempts if final else s.max_attempts
        if conn is None:
            with self.pool.connection() as conn:
                state = repository.fail(conn, run, s.id, error, max_attempts, s.backoff_seconds)
        else:
            state = repository.fail(conn, run, s.id, error, max_attempts, s.backoff_seconds)
        log.warning("task %s is %s: %s", run.task_id, state or "no longer ours", error)


def build_worker(settings: Settings, pool: ConnectionPool) -> Worker:
    """The worker as it runs: PostgreSQL serving data and context, rules from `rule_source`, both model tiers."""
    from .context import PgContextReader
    from .notify import LogNotifier
    from .semantic import LotusModel
    from .tasks.registry import Deps, build_handlers, rule_source
    from .vitals.pg import PgVitalsReader

    s = settings

    def model(base_url: str | None, name: str | None) -> LotusModel:
        return LotusModel(
            base_url=base_url or s.llm_base_url,
            model=name or s.llm_model,
            api_key=s.llm_api_key,
            max_batch_size=s.llm_concurrency,
            timeout_seconds=s.llm_timeout_seconds,
        )

    deps = Deps(
        vitals=PgVitalsReader(pool),
        context=PgContextReader(pool),
        rules=rule_source(s, pool),
        light=model(s.llm_light_base_url, s.llm_light_model),
        heavy=model(s.llm_heavy_base_url, s.llm_heavy_model),
        pool=pool,
    )
    return Worker(pool, build_handlers(deps, s.template_list), LogNotifier(), s)
