"""``tos_runtime.compose._construction_config`` — the ``construction.yaml`` loader (TOS ``run``"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from tos_runtime.compose._types import ConstructionConfig
from tos_runtime.venue._policy_primitives import (
    ActionClassToken,
    FilledStrNonBlank,
    PolicyDocumentModel,
    render_validation_error,
)

__all__ = [
    "CONSTRUCTION_CONFIG_NAME",
    "ConstructionConfigError",
    "load_construction_config",
]

CONSTRUCTION_CONFIG_NAME = "construction.yaml"


class ConstructionConfigError(Exception):
    """Raised when ``construction.yaml`` is missing, malformed, carries an unrecognized"""


class ConstructionConfigDocument(PolicyDocumentModel):
    """``construction.yaml`` — the one deployment coordinate a ``run`` constructs against."""

    account: FilledStrNonBlank
    instrument: FilledStrNonBlank
    action_class: ActionClassToken
    instrument_class: FilledStrNonBlank
    outbound_side: FilledStrNonBlank
    price_field_key: FilledStrNonBlank
    shape_price_field_key: FilledStrNonBlank
    close_price_field_key: FilledStrNonBlank | None = None


def load_construction_config(path: Path) -> ConstructionConfig:
    """Load + fail-closed-validate ``construction.yaml`` from ``path`` (shaped like"""
    if not path.is_file():
        raise ConstructionConfigError(f"construction config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConstructionConfigError(
            f"construction config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConstructionConfigError(
            f"construction config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise ConstructionConfigError(
            f"{path}: construction config must be a top-level mapping"
        )
    try:
        document = ConstructionConfigDocument.model_validate(raw)
    except ValidationError as exc:
        raise ConstructionConfigError(
            render_validation_error(exc, path, "construction config")
        ) from exc
    return ConstructionConfig(
        account=document.account,
        instrument=document.instrument,
        price=None,
        action_class=document.action_class,
        instrument_class=document.instrument_class,
        outbound_side=document.outbound_side,
        price_field_key=document.price_field_key,
        shape_price_field_key=document.shape_price_field_key,
        close_price_field_key=document.close_price_field_key,
    )
