"""Scenarios: what is in the store, and which load runs against it. See ``scenarios/*.toml``."""

import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .operations import OPERATIONS, UPLOAD

FOLDER = Path(__file__).parent / "scenarios"
ARRIVALS = ("rate", "clients", "speed")


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class DataSpec:
    """Generated personas. ``copies`` stores every persona that many times as separate patients."""

    profile: str
    personas: int | None = None
    days: int | None = None
    seed: int | None = None
    copies: int = 1


@dataclass(frozen=True, slots=True)
class Load:
    """One stream of requests with exactly one arrival model.

    - ``rate``: requests per second that arrive at random, whether or not earlier ones are answered
    - ``clients``: users that each send the next request when the last one is answered
    - ``speed``: uploads at their original sync times, that many times faster
    """

    operation: str
    arrival: str
    amount: float
    params: Mapping[str, Any]
    data: DataSpec | None = None

    @property
    def label(self) -> str:
        unit = {"rate": "/s", "clients": " clients", "speed": "x"}[self.arrival]
        return f"{self.amount:g}{unit}"


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    seconds: float
    warmup: float
    loads: tuple[Load, ...]


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    description: str
    data: tuple[DataSpec, ...]
    steps: tuple[Step, ...]
    source: str = field(repr=False, default="")


def _data(raw: Mapping[str, Any], where: str) -> DataSpec:
    try:
        spec = DataSpec(**raw)
    except TypeError as error:
        raise ScenarioError(f"{where}: {error}") from None
    if spec.copies < 1:
        raise ScenarioError(f"{where}: copies must be at least 1")
    return spec


def _loads(raw: Mapping[str, Any], where: str) -> list[Load]:
    """One load per swept amount."""
    raw = dict(raw)
    operation = raw.pop("operation", None)
    if operation not in OPERATIONS:
        raise ScenarioError(f"{where}: unknown operation {operation!r}; known: {', '.join(OPERATIONS)}")
    arrival = [name for name in ARRIVALS if name in raw]
    if len(arrival) != 1:
        raise ScenarioError(f"{where}: needs exactly one of {', '.join(ARRIVALS)}")
    amounts = raw.pop(arrival[0])
    amounts = amounts if isinstance(amounts, list) else [amounts]
    if not amounts or min(amounts) <= 0:
        raise ScenarioError(f"{where}: {arrival[0]} must be positive")
    if arrival[0] == "speed" and operation != UPLOAD:
        raise ScenarioError(f"{where}: speed only applies to uploads")
    data = raw.pop("data", None)
    if (data is not None) != (operation == UPLOAD):
        raise ScenarioError(f"{where}: uploads need a data table, and only uploads do")
    if unknown := {*raw} - {*OPERATIONS[operation].params}:
        raise ScenarioError(f"{where}: unknown settings {', '.join(sorted(unknown))}")
    params = {**OPERATIONS[operation].params, **raw}
    spec = _data(data, f"{where}.data") if data is not None else None
    return [Load(operation, arrival[0], float(amount), params, spec) for amount in amounts]


def _steps(raw: Mapping[str, Any]) -> Iterator[Step]:
    name = raw.get("name")
    if not name or (unknown := {*raw} - {"name", "seconds", "warmup", "load"}):
        raise ScenarioError(f"step {name!r}: needs a name and allows only seconds, warmup and load, not {unknown}")
    swept = [_loads(load, f"step {name!r}, load {k + 1}") for k, load in enumerate(raw.get("load", []))]
    if not swept:
        raise ScenarioError(f"step {name!r}: needs at least one load")
    points = max(len(loads) for loads in swept)
    if any(len(loads) not in (1, points) for loads in swept):
        raise ScenarioError(f"step {name!r}: swept loads need the same number of values")
    for k in range(points):
        loads = tuple(loads[k if len(loads) > 1 else 0] for loads in swept)
        yield Step(name, float(raw.get("seconds", 20)), float(raw.get("warmup", 3)), loads)


def load_scenario(name: str | Path) -> Scenario:
    """Load a bundled scenario by name, or a scenario file by path."""
    path = FOLDER / f"{name}.toml"
    if not path.is_file():
        path = Path(name)
    if not path.is_file():
        raise ScenarioError(f"Unknown scenario {str(name)!r}; bundled: {', '.join(p.stem for p in scenario_files())}")
    text = path.read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    if unknown := {*raw} - {"description", "data", "step"}:
        raise ScenarioError(f"{path.name}: unknown tables {', '.join(sorted(unknown))}")
    data = tuple(_data(item, f"data {k + 1}") for k, item in enumerate(raw.get("data", [])))
    steps = tuple(step for item in raw.get("step", []) for step in _steps(item))
    if not steps:
        raise ScenarioError(f"{path.name}: needs at least one step")
    reads = any(OPERATIONS[load.operation].needs_patient for step in steps for load in step.loads)
    if reads and not data:
        raise ScenarioError(f"{path.name}: reads need stored data; add a [[data]] table")
    return Scenario(path.stem, raw.get("description", ""), data, steps, text)


def scenario_files() -> list[Path]:
    return sorted(FOLDER.glob("*.toml"))
