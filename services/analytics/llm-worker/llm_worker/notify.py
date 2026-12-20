"""Where a clinician is told about a finding. The notification is already stored in `tasks.notifications` when this
runs (after the commit); a notifier only delivers it."""

import logging
from typing import Protocol

from .tasks.model import Notification, TaskRun

log = logging.getLogger(__name__)


class Notifier(Protocol):
    def notify(self, run: TaskRun, notification: Notification) -> None: ...


class LogNotifier:
    """Stand-in for the clinician channel."""

    def notify(self, run: TaskRun, notification: Notification) -> None:
        log.info(
            "[notify] %s on %s: %s (rule %s, task %s)",
            notification.patient_id,
            notification.night_date,
            notification.verdict,
            notification.rule_id,
            run.task_id,
        )
