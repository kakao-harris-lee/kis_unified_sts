"""Release-admission runtime config loader (design #40 §5 order 6, lane R item 4)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import ValidationError

from tos_runtime.release.verdict import AdmissionResult, ReleaseRestriction
from tos_runtime.venue._policy_primitives import (
    FilledStr,
    FilledStrNonBlank,
    PolicyDocumentModel,
    enum_token,
    render_validation_error,
)

__all__ = [
    "ReleaseAdmissionConfig",
    "ReleaseAdmissionConfigError",
    "load_release_config",
]

AdmissionResultToken = Annotated[AdmissionResult, enum_token(AdmissionResult)]


class ReleaseAdmissionConfigError(Exception):
    """Raised when the release-admission config is missing, malformed, or"""


@dataclass(frozen=True)
class ReleaseAdmissionConfig:
    """Fully-valued release-admission runtime configuration."""

    expected_code_digest: str
    expected_dependency_set_digest: str
    admission_result: AdmissionResult
    restriction_state_resolved: bool
    restriction_present: bool
    restriction: ReleaseRestriction | None


class ReleaseRestrictionBlock(PolicyDocumentModel):
    """The ``restriction`` block — the declared shape of one active release restriction."""

    restriction_id: FilledStr
    restriction_generation: int
    trigger_class: str | None = None


class ReleaseAdmissionDocument(PolicyDocumentModel):
    """``release.yaml`` — the two digests boot admission compares, the operator-signed verdict, and the restriction snapshot."""

    expected_code_digest: FilledStrNonBlank
    expected_dependency_set_digest: FilledStrNonBlank
    admission_result: AdmissionResultToken
    restriction_state_resolved: bool
    restriction_present: bool
    # SAFETY: the block stays untyped HERE because it is read only when restriction_present is true — the template ships it all-null, so declaring its shape at this level would refuse every deployment that correctly states "no restriction applies"
    restriction: Any = None


def load_release_config(path: Path) -> ReleaseAdmissionConfig:
    """Load + validate the release-admission config file, fail-closed."""
    if not path.is_file():
        raise ReleaseAdmissionConfigError(
            f"release-admission config file not found: {path}"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseAdmissionConfigError(
            f"release-admission config file could not be read: {path}"
        ) from exc
    try:
        raw: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ReleaseAdmissionConfigError(
            f"release-admission config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise ReleaseAdmissionConfigError(
            f"release-admission config file must be a top-level mapping: {path} "
            f"(got {type(raw)!r})"
        )
    try:
        document = ReleaseAdmissionDocument.model_validate(raw)
    except ValidationError as exc:
        raise ReleaseAdmissionConfigError(
            render_validation_error(exc, path, "release-admission config")
        ) from exc
    restriction: ReleaseRestriction | None = None
    if document.restriction_present:
        try:
            block = ReleaseRestrictionBlock.model_validate(document.restriction)
        except ValidationError as exc:
            raise ReleaseAdmissionConfigError(
                render_validation_error(
                    exc, path, "release-admission config 'restriction'"
                )
            ) from exc
        restriction = ReleaseRestriction(
            restriction_id=block.restriction_id,
            restriction_generation=block.restriction_generation,
            trigger_class=block.trigger_class,
        )
    return ReleaseAdmissionConfig(
        expected_code_digest=document.expected_code_digest,
        expected_dependency_set_digest=document.expected_dependency_set_digest,
        admission_result=document.admission_result,
        restriction_state_resolved=document.restriction_state_resolved,
        restriction_present=document.restriction_present,
        restriction=restriction,
    )
