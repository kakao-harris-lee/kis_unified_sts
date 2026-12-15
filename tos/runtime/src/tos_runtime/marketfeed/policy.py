"""``tos_runtime.marketfeed.policy`` — the Critical Input Policy (CIP) loader (TOS tick-source"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import AfterValidator, Field, ValidationError, field_validator
from tos.canonical import CanonicalizationScheme

from tos_runtime.venue._policy_primitives import (
    FilledStr,
    PolicyDocumentModel,
    PositiveInt,
    render_validation_error,
)

__all__ = [
    "CRITICAL_INPUT_POLICY_CONFIG_NAME",
    "CriticalInputFieldPolicy",
    "CriticalInputPolicyConfigError",
    "LoadedCriticalInputPolicy",
    "load_critical_input_policy",
]

CRITICAL_INPUT_POLICY_CONFIG_NAME = "critical_input_policy.yaml"


class CriticalInputPolicyConfigError(RuntimeError):
    """A Critical Input Policy instance YAML is missing, malformed, or carries an unfilled"""


def _refuse_blank(value: str) -> str:
    # SAFETY: a whitespace-only leaf reads as filled in a diff but names no field, unit or principal — it would be sealed into the policy digest as a value nobody chose
    if not value.strip():
        raise ValueError("is still null (named-TBD) or not a non-empty string")
    return value


CipFilledStr = Annotated[FilledStr, AfterValidator(_refuse_blank)]


@dataclass(frozen=True)
class CriticalInputFieldPolicy:
    """One governed field admission rule (plan §2 decision 2, item (ii)/(iii))."""

    field_key: str
    unit: str
    scale: str
    multiplier: str
    sign: str
    max_age_ms: int


@dataclass(frozen=True)
class LoadedCriticalInputPolicy:
    """A loaded, digest-computed Critical Input Policy (module docstring)."""

    policy_id: str
    policy_version: str
    policy_generation: int
    issuer_principal_id: str
    environment: str
    decision_class: str
    intended_use: str
    fields: tuple[CriticalInputFieldPolicy, ...]
    fields_by_key: Mapping[str, CriticalInputFieldPolicy]
    canonical_digest: str


class CriticalInputFieldRow(PolicyDocumentModel):
    """One ``fields`` row — the admission rule for one DSL-visible field key."""

    field_key: CipFilledStr
    unit: CipFilledStr
    scale: CipFilledStr
    multiplier: CipFilledStr
    sign: CipFilledStr
    # SAFETY: a non-positive freshness ceiling would admit nothing or everything, never a bound
    max_age_ms: PositiveInt


class CriticalInputPolicyDocument(PolicyDocumentModel):
    """The whole ``critical_input_policy.yaml`` INSTANCE document."""

    policy_id: CipFilledStr
    policy_version: CipFilledStr
    policy_generation: int
    issuer_principal_id: CipFilledStr
    environment: CipFilledStr
    decision_class: CipFilledStr
    intended_use: CipFilledStr
    # SAFETY: a policy that declares no admissible field admits nothing — almost certainly a misfill, not a deliberate deny-all (a disabled CIS should not be wired up at all)
    fields: Annotated[list[CriticalInputFieldRow], Field(min_length=1)]

    @field_validator("fields")
    @classmethod
    def _one_rule_per_field_key(
        cls, rows: list[CriticalInputFieldRow]
    ) -> list[CriticalInputFieldRow]:
        # SAFETY: two rules for one field have no single admissible reading, so which unit/freshness bound applies would depend on iteration order
        seen: set[str] = set()
        for row in rows:
            if row.field_key in seen:
                raise ValueError(
                    f"field_key {row.field_key!r} is a duplicate of an earlier entry"
                )
            seen.add(row.field_key)
        return rows


def _load_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise CriticalInputPolicyConfigError(
            f"critical input policy config file not found: {path}"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CriticalInputPolicyConfigError(
            f"critical input policy config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CriticalInputPolicyConfigError(
            f"critical input policy config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise CriticalInputPolicyConfigError(
            f"{path}: critical input policy config must be a top-level mapping"
        )
    return raw


def _covered_content(
    *,
    policy_id: str,
    policy_version: str,
    policy_generation: int,
    issuer_principal_id: str,
    environment: str,
    decision_class: str,
    intended_use: str,
    fields: tuple[CriticalInputFieldPolicy, ...],
) -> dict[str, Any]:
    """The digest preimage — every loaded field, key-sorted by the canonicalizer at digest time"""
    return {
        "policy_id": policy_id,
        "policy_version": policy_version,
        "policy_generation": policy_generation,
        "issuer_principal_id": issuer_principal_id,
        "environment": environment,
        "decision_class": decision_class,
        "intended_use": intended_use,
        "fields": [
            {
                "field_key": f.field_key,
                "unit": f.unit,
                "scale": f.scale,
                "multiplier": f.multiplier,
                "sign": f.sign,
                "max_age_ms": f.max_age_ms,
            }
            for f in fields
        ],
    }


def load_critical_input_policy(
    path: Path, *, scheme: CanonicalizationScheme
) -> LoadedCriticalInputPolicy:
    """Load and fail-closed-validate a Critical Input Policy INSTANCE document from ``path``."""
    raw = _load_mapping(path)
    try:
        document = CriticalInputPolicyDocument.model_validate(raw)
    except ValidationError as exc:
        raise CriticalInputPolicyConfigError(
            render_validation_error(exc, path, "critical input policy")
        ) from exc

    fields = tuple(
        CriticalInputFieldPolicy(
            field_key=row.field_key,
            unit=row.unit,
            scale=row.scale,
            multiplier=row.multiplier,
            sign=row.sign,
            max_age_ms=row.max_age_ms,
        )
        for row in document.fields
    )
    return LoadedCriticalInputPolicy(
        policy_id=document.policy_id,
        policy_version=document.policy_version,
        policy_generation=document.policy_generation,
        issuer_principal_id=document.issuer_principal_id,
        environment=document.environment,
        decision_class=document.decision_class,
        intended_use=document.intended_use,
        fields=fields,
        fields_by_key={f.field_key: f for f in fields},
        canonical_digest=scheme.compute_digest(
            _covered_content(
                policy_id=document.policy_id,
                policy_version=document.policy_version,
                policy_generation=document.policy_generation,
                issuer_principal_id=document.issuer_principal_id,
                environment=document.environment,
                decision_class=document.decision_class,
                intended_use=document.intended_use,
                fields=fields,
            )
        ),
    )
