"""The signal catalog (catalog.yaml), loaded and validated once."""

from functools import cache
from importlib.resources import files
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1)
    unit: str = Field(min_length=1)


class SeriesSpec(_Entry):
    measure: Literal["instant", "cumulative"]


class MetricSpec(_Entry):
    period: Literal["night", "day"]
    aggregate: Literal["mean", "p10", "sum", "count", "ratio", "clock"]
    direction: Literal["up", "down"]  # the direction that is worse for the patient
    min_scale: float = Field(gt=0)  # floor of the baseline spread (1.4826 * MAD), so z stays meaningful
    source_series: str | None = None
    comparable_across_sources: bool = True
    caveat: str | None = None


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    series: dict[str, SeriesSpec]
    metrics: dict[str, MetricSpec]


@cache
def catalog() -> Catalog:
    return Catalog.model_validate(yaml.safe_load(files(__package__).joinpath("catalog.yaml").read_text()))
