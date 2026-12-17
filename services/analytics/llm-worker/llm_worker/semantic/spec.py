"""Operator specs: what a semantic operator should do, written in natural language.

A spec is data, not code: the wording of each step lives in `llm_worker/operators/*.yaml`; changing it means editing
the spec and bumping its version, which is stored with every result.
"""

from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_SLOT = re.compile(r"<<(\w+)>>")


class SpecError(ValueError):
    pass


class OperatorSpec(BaseModel):
    name: str
    version: int = 1
    kind: str  # map | agg | anything registered with register_operator
    tier: Literal["light", "heavy"] | None = None  # which model runs it; required for the bundled specs
    description: str = ""
    instruction: str  # LOTUS langex: natural language with {column} placeholders
    max_tokens: int = Field(default=256, gt=0)

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"

    def columns(self) -> set[str]:
        return set(_PLACEHOLDER.findall(self.instruction))

    def check_columns(self, available: set[str]) -> None:
        unknown = self.columns() - available
        if unknown:
            raise SpecError(f"{self.ref} references unknown columns {sorted(unknown)}; available: {sorted(available)}")
        if not self.columns():
            raise SpecError(f"{self.ref} must reference at least one column, e.g. {{context}}")

    def fill(self, **slots: str) -> OperatorSpec:
        """Put request text (a question, a criterion) into the spec's <<slots>>.

        Slots carry meaning only: braces in the text are neutralised, so a question can never reference a column.
        """
        missing = set(_SLOT.findall(self.instruction)) - set(slots)
        if missing:
            raise SpecError(f"{self.ref} needs a value for {sorted(missing)}")

        def value(match: re.Match) -> str:
            text = str(slots[match.group(1)]).replace("{", "(").replace("}", ")")
            return _SLOT.sub("", text).strip()

        return self.model_copy(update={"instruction": _SLOT.sub(value, self.instruction)})

    @classmethod
    def from_file(cls, path: Path) -> OperatorSpec:
        return cls.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def load_spec(name: str, directory: Path | None = None) -> OperatorSpec:
    """Load a spec from llm_worker/operators/<name>.yaml (or another directory). It must say which tier runs it."""
    path = (Path(directory) if directory else files("llm_worker.operators")).joinpath(f"{name}.yaml")
    if not path.is_file():
        raise SpecError(f"no operator spec named {name!r}")
    spec = OperatorSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if spec.tier is None:
        raise SpecError(f"{spec.ref} must declare its model tier (tier: light or tier: heavy)")
    return spec
