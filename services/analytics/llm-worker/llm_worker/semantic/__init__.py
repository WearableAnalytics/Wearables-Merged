"""Semantic operators (LOTUS) over rendered evidence: natural-language specs, run against an OpenAI-compatible model.
Imported only by the handlers that call a model, never by the queue contract."""

from .model import LLMUnavailable, LotusModel
from .operators import OPERATORS, OperatorResult, SemanticOperator, build_operator, register_operator
from .spec import OperatorSpec, SpecError, load_spec

__all__ = [
    "LLMUnavailable",
    "LotusModel",
    "OPERATORS",
    "OperatorResult",
    "OperatorSpec",
    "SemanticOperator",
    "SpecError",
    "build_operator",
    "load_spec",
    "register_operator",
]
