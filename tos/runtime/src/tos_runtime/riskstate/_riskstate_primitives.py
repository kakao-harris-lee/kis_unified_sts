"""``tos_runtime.riskstate._riskstate_primitives`` — the SHARED YAML-parsing helpers both"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BeforeValidator

__all__ = [
    "NonNegativeDecimal",
    "UnreadTemplateLeaf",
]


def _nonnegative_decimal(value: Any) -> Any:
    # SAFETY: a magnitude is authored as a decimal-shaped string or int so no float rounding ever reaches a risk limit, and a negative ceiling would admit every proposal instead of bounding it
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("must be a decimal-shaped string or int")
    try:
        magnitude = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("is not a valid decimal") from None
    # SAFETY: a NaN compares false against every bound, so it would slip past the sign check below and be sealed as a ceiling no comparison can ever refuse — and comparing one raises decimal.InvalidOperation, which is not a ValueError and would escape this loader as something other than a config error
    if not magnitude.is_finite():
        raise ValueError(f"must be a finite decimal (got {value!r})")
    if magnitude < 0:
        raise ValueError(f"must be non-negative (got {magnitude})")
    return magnitude


NonNegativeDecimal = Annotated[Decimal, BeforeValidator(_nonnegative_decimal)]

UnreadTemplateLeaf = Any
