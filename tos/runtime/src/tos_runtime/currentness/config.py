"""Currentness runtime config loader (design #40 §5 order 6, lane R)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import Field, ValidationError, field_validator
from tos.cur import RETIRED_DIMENSION_KEYS, DimensionKey

from tos_runtime.venue._policy_primitives import (
    NonNegativeInt,
    PolicyDocumentModel,
    enum_token,
    render_validation_error,
)

__all__ = ["CurrentnessConfig", "CurrentnessConfigError", "load_currentness_config"]


class CurrentnessConfigError(Exception):
    """Raised when the currentness config is missing, malformed, or carries"""


DimensionKeyToken = Annotated[DimensionKey, enum_token(DimensionKey)]


@dataclass(frozen=True)
class CurrentnessConfig:
    """Fully-valued currentness runtime configuration."""

    max_claim_to_send_bound_ms: int
    required_dimensions: tuple[DimensionKey, ...]


class CurrentnessConfigDocument(PolicyDocumentModel):
    """``currentness.yaml`` — the claim-to-send bound and the dimensions it is required over."""

    max_claim_to_send_bound_ms: NonNegativeInt = Field(
        alias="B_capability_claim_to_send"
    )
    required_dimensions: Annotated[list[DimensionKeyToken], Field(min_length=1)]

    @field_validator("required_dimensions")
    @classmethod
    def _dimensions_are_live_and_distinct(
        cls, dimensions: list[DimensionKey]
    ) -> list[DimensionKey]:
        # SAFETY: a retired DimensionKey names a currentness axis nothing measures any more, so requiring it would either never be satisfiable or be silently dropped
        retired = [key.value for key in dimensions if key in RETIRED_DIMENSION_KEYS]
        if retired:
            raise ValueError(
                f"names a retired DimensionKey (plan S2-b): {retired!r} — remove it"
            )
        # SAFETY: a duplicate entry makes the required count disagree with the number of distinct axes actually covered
        if len(set(dimensions)) != len(dimensions):
            raise ValueError("carries a duplicate DimensionKey entry")
        return dimensions


def load_currentness_config(path: Path) -> CurrentnessConfig:
    """Load + validate the currentness config file, fail-closed."""
    if not path.is_file():
        raise CurrentnessConfigError(f"currentness config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CurrentnessConfigError(
            f"currentness config file could not be read: {path}"
        ) from exc
    try:
        raw: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CurrentnessConfigError(
            f"currentness config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise CurrentnessConfigError(
            f"currentness config file must be a top-level mapping: {path} "
            f"(got {type(raw)!r})"
        )
    try:
        document = CurrentnessConfigDocument.model_validate(raw)
    except ValidationError as exc:
        raise CurrentnessConfigError(
            render_validation_error(exc, path, "currentness config")
        ) from exc
    return CurrentnessConfig(
        max_claim_to_send_bound_ms=document.max_claim_to_send_bound_ms,
        required_dimensions=tuple(document.required_dimensions),
    )
