"""``tos_runtime.riskstate._riskstate_primitives`` — the SHARED YAML-parsing helpers both"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

from pydantic import BeforeValidator

from tos_runtime.venue._policy_primitives import (
    TEMPLATE_MAPPING_KEYS,
    VenuePolicyConfigError,
    require_list,
    require_str_list,
)

__all__ = [
    "RISK_TEMPLATE_MAPPING_KEYS",
    "NonNegativeDecimal",
    "UnreadTemplateLeaf",
    "require_explicit_list_str",
    "require_nonnegative_decimal",
]

RISK_TEMPLATE_MAPPING_KEYS: tuple[str, ...] = (
    *TEMPLATE_MAPPING_KEYS,
    "hard_safety_envelope",
    "runtime_safety_profile",
)


def _nonnegative_decimal(value: Any) -> Any:
    # SAFETY: a magnitude is authored as a decimal-shaped string or int so no float rounding ever reaches a risk limit, and a negative ceiling would admit every proposal instead of bounding it
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("must be a decimal-shaped string or int")
    try:
        magnitude = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("is not a valid decimal") from None
    if magnitude < 0:
        raise ValueError(f"must be non-negative (got {magnitude})")
    return magnitude


NonNegativeDecimal = Annotated[Decimal, BeforeValidator(_nonnegative_decimal)]

UnreadTemplateLeaf = Any


def require_explicit_list_str(
    raw: Mapping[str, Any], key: str, path: Path, ctx: str
) -> tuple[str, ...]:
    """An explicit-list-of-strings top-level policy key (``[]`` accepted) — shared by every"""
    entries = require_list(dict(raw), key, path, ctx)
    return require_str_list(entries, path, f"{ctx}.{key}")


def require_nonnegative_decimal(value: Any, path: Path, ctx: str) -> Decimal:
    """A decimal-shaped, non-negative magnitude — shared by ARE's ``effective_limits`` and"""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise VenuePolicyConfigError(
            f"{path}: {ctx} must be a decimal-shaped string or int"
        )
    try:
        magnitude = Decimal(str(value))
    except InvalidOperation as exc:
        raise VenuePolicyConfigError(f"{path}: {ctx} is not a valid decimal") from exc
    if magnitude < 0:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} must be non-negative (got {magnitude})"
        )
    return magnitude
