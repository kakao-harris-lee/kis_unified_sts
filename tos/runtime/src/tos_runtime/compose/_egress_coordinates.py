"""Operator-configured egress coordinates + capsule-terminus stand-in"""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import Field, ValidationError, model_validator

from tos_runtime.compose._types import ConstructionConfig
from tos_runtime.venue._policy_primitives import (
    FilledStr,
    NonEmptyStr,
    PolicyDocumentModel,
    render_validation_error,
)

__all__ = [
    "EgressCoordinateConfigError",
    "EgressCoordinatesConfig",
    "load_egress_coordinates",
]

_ENVIRONMENT_LABEL_TOKEN = "{environment_label}"


class EgressCoordinateConfigError(Exception):
    """Raised when the egress-coordinates config is missing, malformed,"""


@dataclass(frozen=True)
class EgressCoordinatesConfig:
    """The 8 ``EgressCoordinateSet`` authorized-coordinate literals plus"""

    endpoint: str
    action: str
    method: str
    route_identity: str
    credential_generation: int
    broker_session_generation: int
    egress_generation: int
    active_principal: str
    capsule_terminus_fields: tuple[str, ...]


class AttestedStr(PolicyDocumentModel):
    """One attested string coordinate — the operator writes it under ``value``."""

    value: FilledStr


class AttestedInt(PolicyDocumentModel):
    """One attested integer coordinate."""

    value: int


class AttestedTerminusFields(PolicyDocumentModel):
    """``capsule_terminus_fields`` — the ``ConstructionConfig`` field names the capsule ends at."""

    value: Annotated[list[NonEmptyStr], Field(min_length=1)]

    @model_validator(mode="after")
    def _names_exist_on_construction_config(self) -> AttestedTerminusFields:
        # SAFETY: a name that is not a ConstructionConfig field reads as an attested terminus but resolves to nothing, so the capsule would end at fewer coordinates than the operator attested
        known_fields = {f.name for f in fields(ConstructionConfig)}
        unknown = [name for name in self.value if name not in known_fields]
        if unknown:
            raise ValueError(
                f"names field(s) not present on ConstructionConfig: {unknown!r} — "
                "refusing to start"
            )
        return self


class EgressCoordinatesDocument(PolicyDocumentModel):
    """The whole egress-coordinates config document."""

    endpoint: AttestedStr
    action: AttestedStr
    method: AttestedStr
    route_identity: AttestedStr
    credential_generation: AttestedInt
    broker_session_generation: AttestedInt
    egress_generation: AttestedInt
    active_principal: AttestedStr
    capsule_terminus_fields: AttestedTerminusFields


def load_egress_coordinates(
    path: Path, *, environment_label: str
) -> EgressCoordinatesConfig:
    """Load + fail-closed-validate the egress-coordinates config from"""
    if not path.is_file():
        raise EgressCoordinateConfigError(
            f"egress-coordinates config file not found: {path}"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EgressCoordinateConfigError(
            f"egress-coordinates config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise EgressCoordinateConfigError(
            f"egress-coordinates config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise EgressCoordinateConfigError(
            f"egress-coordinates config file must be a top-level mapping: {path}"
        )
    try:
        document = EgressCoordinatesDocument.model_validate(raw)
    except ValidationError as exc:
        raise EgressCoordinateConfigError(
            render_validation_error(exc, path, "egress-coordinates config")
        ) from exc

    return EgressCoordinatesConfig(
        endpoint=document.endpoint.value,
        action=document.action.value,
        method=document.method.value,
        route_identity=document.route_identity.value,
        credential_generation=document.credential_generation.value,
        broker_session_generation=document.broker_session_generation.value,
        egress_generation=document.egress_generation.value,
        active_principal=document.active_principal.value.replace(
            _ENVIRONMENT_LABEL_TOKEN, environment_label
        ),
        capsule_terminus_fields=tuple(document.capsule_terminus_fields.value),
    )
