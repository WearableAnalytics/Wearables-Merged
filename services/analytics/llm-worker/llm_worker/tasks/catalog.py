"""The task templates of this release, defined once for both sides.

Submitting (`check`) rejects an unknown template, a trigger the template does not allow, or invalid params. The
worker runs one handler per entry and asks `may_notify` before writing a notification. Permissions belong to the
template, not to whoever submits it.
"""

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from .model import TaskRequest, Trigger
from .params import PatientWindow, ShiftSlot


class TaskRejected(ValueError):
    pass


class UnknownTemplate(TaskRejected):
    pass


class TriggerNotAllowed(TaskRejected):
    pass


class InvalidParams(TaskRejected):
    pass


@dataclass(frozen=True)
class TemplateSpec:
    name: str
    triggers: frozenset[Trigger]
    priority: int  # lower runs first
    batch_size: int  # tasks of this template claimed together
    params: type[BaseModel]
    notifies_on: Trigger | None = None  # the only trigger under which a result may notify a clinician

    def parse(self, params: dict[str, Any]) -> BaseModel:
        try:
            return self.params.model_validate(params)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'params'}: {e['msg']}" for e in exc.errors())
            raise InvalidParams(f"{self.name}: {problems}") from None

    def normalise(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.parse(params).model_dump(mode="json")


PATIENT_EXPLAIN = TemplateSpec(
    name="patient_explain",
    triggers=frozenset({"chat"}),
    priority=10,
    batch_size=1,
    params=PatientWindow,
)

# "chat" is "run now" from the scheduler page: a report, never a notification
SHIFT_REVIEW = TemplateSpec(
    name="shift_review",
    triggers=frozenset({"schedule", "chat"}),
    priority=5,
    batch_size=1,
    params=ShiftSlot,
    notifies_on="schedule",
)

CATALOG: dict[str, TemplateSpec] = {t.name: t for t in (PATIENT_EXPLAIN, SHIFT_REVIEW)}


def get(template: str) -> TemplateSpec:
    spec = CATALOG.get(template)
    if spec is None:
        raise UnknownTemplate(f"unknown template {template!r}; available: {', '.join(sorted(CATALOG))}")
    return spec


def check(request: TaskRequest) -> TaskRequest:
    """The request with normalised params, or TaskRejected."""
    spec = get(request.template)
    if request.trigger not in spec.triggers:
        allowed = ", ".join(sorted(spec.triggers))
        raise TriggerNotAllowed(f"{spec.name} cannot be started from {request.trigger} (only: {allowed})")
    return request.model_copy(update={"params": spec.normalise(request.params)})


def may_notify(template: str, trigger: str) -> bool:
    spec = CATALOG.get(template)
    return spec is not None and spec.notifies_on == trigger
