"""Operator-configured ``EngineConfiguration`` bounds (pre-merge fix F5,"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from tos_runtime.venue._policy_primitives import (
    PolicyDocumentModel,
    render_validation_error,
)

__all__ = ["EngineConfig", "EngineConfigError", "load_engine_config"]


class EngineConfigError(Exception):
    """Raised when the engine config is missing, malformed, or carries an"""


@dataclass(frozen=True)
class EngineConfig:
    """The two operator-configured ``EngineConfiguration`` bounds (module"""

    dsl_evaluation_budget_steps: int
    max_unresolved_send_per_scope: int


class EngineConfigDocument(PolicyDocumentModel):
    """``engine.yaml`` — the declared shape of the two bounds."""

    dsl_evaluation_budget_steps: int
    max_unresolved_send_per_scope: int


def load_engine_config(path: Path) -> EngineConfig:
    """Load + fail-closed-validate the engine bounds from ``path`` (shaped"""
    if not path.is_file():
        raise EngineConfigError(f"engine config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EngineConfigError(
            f"engine config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise EngineConfigError(
            f"engine config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise EngineConfigError(
            f"engine config file must be a top-level mapping: {path}"
        )
    try:
        document = EngineConfigDocument.model_validate(raw)
    except ValidationError as exc:
        raise EngineConfigError(
            render_validation_error(exc, path, "engine config")
        ) from exc
    return EngineConfig(
        dsl_evaluation_budget_steps=document.dsl_evaluation_budget_steps,
        max_unresolved_send_per_scope=document.max_unresolved_send_per_scope,
    )
