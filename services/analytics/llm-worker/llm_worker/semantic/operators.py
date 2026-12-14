"""Semantic operators (LOTUS) behind one registry, so new kinds plug in without touching existing ones.

    @register_operator("filter")
    class SemFilter: ...       # e.g. LOTUS sem_filter, when a template needs one

The worker only calls `build_operator(spec, columns)` and then `op(df, model)`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import pandas as pd

from .model import LotusModel
from .spec import OperatorSpec, SpecError

_SUFFIX = "_sem"


@dataclass(frozen=True)
class OperatorResult:
    values: list[Any]  # map: one text per row; agg: one text
    rationales: list[str | None]
    raw: list[str | None]


class SemanticOperator(Protocol):
    spec: OperatorSpec

    def __call__(self, df: pd.DataFrame, model: LotusModel) -> OperatorResult: ...


OPERATORS: dict[str, type] = {}


def register_operator(kind: str):
    def decorate(cls):
        OPERATORS[kind] = cls
        return cls

    return decorate


def build_operator(spec: OperatorSpec, columns: set[str]) -> SemanticOperator:
    if spec.kind not in OPERATORS:
        raise SpecError(f"unknown operator kind {spec.kind!r}; registered: {sorted(OPERATORS)}")
    spec.check_columns(columns)
    return OPERATORS[spec.kind](spec)


@register_operator("map")
class SemMap:
    """Natural-language transformation per row (e.g. an explanation for the clinician)."""

    def __init__(self, spec: OperatorSpec):
        self.spec = spec

    def __call__(self, df: pd.DataFrame, model: LotusModel) -> OperatorResult:
        if df.empty:
            return OperatorResult([], [], [])
        with model.session(self.spec.max_tokens):
            out = df.reset_index(drop=True).sem_map(
                self.spec.instruction,
                return_raw_outputs=True,
                suffix=_SUFFIX,
                progress_bar_desc=self.spec.ref,
            )
        values = [None if v is None else str(v) for v in out[_SUFFIX]]
        raw = _column(out, f"raw_output{_SUFFIX}", len(df))
        return OperatorResult(values=values, rationales=[None] * len(df), raw=raw)


@register_operator("agg")
class SemAgg:
    """Natural-language aggregation: all rows in, one answer out (e.g. the trajectory over several nights)."""

    def __init__(self, spec: OperatorSpec):
        self.spec = spec

    def __call__(self, df: pd.DataFrame, model: LotusModel) -> OperatorResult:
        if df.empty:
            return OperatorResult([], [], [])
        with model.session(self.spec.max_tokens):
            # long_context_strategy=None: no token counting, which would download a tokenizer
            out = df.reset_index(drop=True).sem_agg(
                self.spec.instruction,
                suffix=_SUFFIX,
                long_context_strategy=None,
                progress_bar_desc=self.spec.ref,
            )
        value = out[_SUFFIX].iloc[0] if len(out) else None
        text = None if value is None or str(value).strip() == "" else str(value).strip()
        return OperatorResult(values=[text], rationales=[None], raw=[text])


def _column(df: pd.DataFrame, name: str, n: int) -> list[str | None]:
    if name not in df.columns:
        return [None] * n
    return [None if v is None or v == "" else str(v) for v in df[name]]
