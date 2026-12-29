"""tos_runtime.venue._policy_primitives — shared YAML-loading primitives and"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
)
from tos.canonical import ArtifactStatus
from tos.venue import ActionClass

__all__ = [
    "VenuePolicyConfigError",
    "TBD_DIGEST",
    "TBD_STR",
    "ACCEPTED_SCHEMA_VERSION",
    "TEMPLATE_MAPPING_KEYS",
]


class VenuePolicyConfigError(RuntimeError):
    """A venue / order-construction policy instance YAML is missing,"""


AcceptedSchemaVersion = Literal["1.0-DRAFT"]

ACCEPTED_SCHEMA_VERSION: AcceptedSchemaVersion = "1.0-DRAFT"

IssuedStatus = Literal["ISSUED"]

TBD_DIGEST = "TBD"

TBD_STR = "TBD"

TEMPLATE_MAPPING_KEYS: tuple[str, ...] = ("authority", "evidence")


class PolicyDocumentModel(BaseModel):
    """Base for every governed-policy document section — the declared shape of one YAML block."""

    # SAFETY: strict refuses the quoted number a YAML author writes by accident instead of coercing it, extra='forbid' refuses a key no rule reads (a misspelled leaf would otherwise be silently dropped and the policy boot as though the operator had never written it), and frozen stops a later stage editing a value already sealed into a canonical digest
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


def _render_location(loc: tuple[int | str, ...]) -> str:
    rendered = ""
    for part in loc:
        if isinstance(part, int) or part == "[key]":
            rendered += f"[{part}]" if isinstance(part, int) else str(part)
        elif rendered:
            rendered += f".{part}"
        else:
            rendered = str(part)
    return rendered or "<document>"


def render_validation_error(exc: ValidationError, path: Path, ctx: str) -> str:
    """One ``<key path>: <reason>`` clause per offending leaf, for the loader's own ConfigError."""
    details = "; ".join(
        f"{_render_location(error['loc'])}: {error['msg']}" for error in exc.errors()
    )
    return f"{path}: {ctx} refused — {details}"


_EnumT = TypeVar("_EnumT", bound=Enum)


def enum_token(enum_cls: type[_EnumT]) -> BeforeValidator:
    """Admit the YAML string naming one member of ``enum_cls`` — strict mode alone demands a member."""

    def convert(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        try:
            return enum_cls(value)
        except ValueError:
            raise ValueError(f"{value!r} is not a known {enum_cls.__name__}") from None

    return BeforeValidator(convert)


def _refuse_named_tbd(value: str) -> str:
    # SAFETY: the literal "TBD" is the template's own unfilled marker — admitting it seals an operator decision nobody made into a canonical digest as though it were a real value
    if value == TBD_STR:
        raise ValueError(
            f"is still the template placeholder {TBD_STR!r} — operator-fill before activation"
        )
    return value


def _refuse_named_tbd_optional(value: str | None) -> str | None:
    return None if value is None else _refuse_named_tbd(value)


def _refuse_named_tbd_entry(values: list[str]) -> list[str]:
    # SAFETY: same marker, one level down — a "TBD" entry inside a rule list is an unfilled leaf, not a value
    if TBD_STR in values:
        raise ValueError(
            f"still carries the template placeholder {TBD_STR!r} — operator-fill before activation"
        )
    return values


def _single_live_scope(values: list[str]) -> list[str]:
    # SAFETY: v1 binds one policy to ONE deployment coordinate — 0 or 2+ entries would activate it over coordinates nobody approved, and an unfilled entry over a coordinate nobody named
    if len(values) != 1:
        raise ValueError(
            "must be a list of EXACTLY one string for a single live scope (v1) — "
            f"got {len(values)}"
        )
    if values[0] == TBD_STR or not values[0].strip():
        raise ValueError(
            f"is still {TBD_STR!r}/empty (named-TBD) — fill the deployment coordinate "
            "before activation"
        )
    return values


def _refuse_blank(value: str) -> str:
    # SAFETY: a whitespace-only leaf reads as filled in a diff but names nothing, so it would be sealed into a digest or a coordinate as a value nobody chose
    if not value.strip():
        raise ValueError("is still null (named-TBD) or not a non-empty string")
    return value


NonEmptyStr = Annotated[str, Field(min_length=1)]

FilledStr = Annotated[str, Field(min_length=1), AfterValidator(_refuse_named_tbd)]

# SAFETY: an EXPLICITLY empty string is an attested value for the KIS wire fields whose own SDK defaults them to "" (SLL_TYPE, CNDT_PRIC) — only the template's own TBD marker is the unfilled decision this family refuses
EmptyOrFilledStr = Annotated[str, AfterValidator(_refuse_named_tbd)]

FilledStrNonBlank = Annotated[FilledStr, AfterValidator(_refuse_blank)]

OptionalFilledStr = Annotated[str | None, AfterValidator(_refuse_named_tbd_optional)]

FilledStrList = Annotated[list[str], AfterValidator(_refuse_named_tbd_entry)]

SingletonScopeList = Annotated[list[str], AfterValidator(_single_live_scope)]

PositiveInt = Annotated[int, Field(gt=0)]

NonNegativeInt = Annotated[int, Field(ge=0)]

ActionClassToken = Annotated[ActionClass, enum_token(ActionClass)]

TemplateRuleList = list[Any]

TemplateMapping = dict[str, Any]


def load_mapping(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise VenuePolicyConfigError(f"{label} config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VenuePolicyConfigError(
            f"{label} config file could not be read: {path}"
        ) from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise VenuePolicyConfigError(
            f"{label} config file is not valid YAML: {path}"
        ) from exc
    if not isinstance(raw, dict):
        raise VenuePolicyConfigError(
            f"{path}: {label} config must be a top-level mapping"
        )
    return raw


def require_str(raw: dict[str, Any], key: str, path: Path, ctx: str) -> str:
    if key not in raw:
        raise VenuePolicyConfigError(f"{path}: {ctx} missing required key {key!r}")
    value = raw[key]
    if not isinstance(value, str) or not value:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} is still null (named-TBD) or not a non-empty string"
        )
    return value


def require_filled_str(raw: dict[str, Any], key: str, path: Path, ctx: str) -> str:
    """Like :func:`require_str`, but ALSO refuses the template's own"""
    value = require_str(raw, key, path, ctx)
    if value == TBD_STR:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} is still the template placeholder {TBD_STR!r}"
        )
    return value


def require_int(raw: dict[str, Any], key: str, path: Path, ctx: str) -> int:
    if key not in raw:
        raise VenuePolicyConfigError(f"{path}: {ctx} missing required key {key!r}")
    value = raw[key]
    if not isinstance(value, int) or isinstance(value, bool):
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} is still null (named-TBD) or not an int"
        )
    return value


def optional_str(raw: dict[str, Any], key: str, path: Path, ctx: str) -> str | None:
    """A nullable string key that must still be PRESENT, named-TBD refused (kernel round #4 K-3)."""
    if key not in raw:
        raise VenuePolicyConfigError(f"{path}: {ctx} missing required key {key!r}")
    value = raw[key]
    if value is None:
        return None
    if not isinstance(value, str):
        raise VenuePolicyConfigError(f"{path}: {ctx} {key!r} must be a string or null")
    if value == TBD_STR:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} is still the template placeholder {TBD_STR!r}"
        )
    return value


def require_list(raw: dict[str, Any], key: str, path: Path, ctx: str) -> list[Any]:
    if key not in raw or raw[key] is None:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} must be an explicit list ([] accepted; "
            "a missing key or null is a named-TBD gap)"
        )
    value = raw[key]
    if not isinstance(value, list):
        raise VenuePolicyConfigError(f"{path}: {ctx} {key!r} must be a list")
    return value


def require_mapping_key(raw: dict[str, Any], key: str, path: Path) -> dict[str, Any]:
    value = raw.get(key)
    if not isinstance(value, dict):
        raise VenuePolicyConfigError(f"{path}: {key!r} must be an explicit mapping")
    return value


def require_nullable_str_key_present(
    raw: dict[str, Any], key: str, path: Path, ctx: str
) -> None:
    """Require ``key`` to be PRESENT (DR-0002 §2.1 "every template key is"""
    if key not in raw:
        raise VenuePolicyConfigError(f"{path}: {ctx} missing required key {key!r}")
    value = raw[key]
    if value is not None and not isinstance(value, str):
        raise VenuePolicyConfigError(f"{path}: {ctx} {key!r} must be a string or null")


def require_str_list(entries: list[Any], path: Path, ctx: str) -> tuple[str, ...]:
    for entry in entries:
        if not isinstance(entry, str):
            raise VenuePolicyConfigError(f"{path}: {ctx} entries must be strings")
    return tuple(entries)


def require_exact_str(
    raw: dict[str, Any], key: str, expected: str, path: Path, ctx: str
) -> None:
    value = raw.get(key)
    if value != expected:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} {key!r} must equal {expected!r} (got {value!r})"
        )


def require_issued_status(raw: dict[str, Any], path: Path) -> None:
    status = raw.get("status")
    if status != ArtifactStatus.ISSUED.value:
        raise VenuePolicyConfigError(
            f"{path}: 'status' must be {ArtifactStatus.ISSUED.value!r} — a "
            f"DRAFT (or any other non-ISSUED) policy cannot be activated "
            f"(got {status!r})"
        )


def check_canonical_digest(
    raw: dict[str, Any], path: Path, computed_digest: str | None, ctx: str
) -> None:
    """Cross-check the document's own ``canonical_digest`` against the"""
    value = raw.get("canonical_digest")
    if value == TBD_DIGEST:
        return
    if not isinstance(value, str):
        raise VenuePolicyConfigError(
            f"{path}: {ctx} canonical_digest must be a string or "
            f"{TBD_DIGEST!r} (got {value!r})"
        )
    if value != computed_digest:
        raise VenuePolicyConfigError(
            f"{path}: {ctx} canonical_digest {value!r} != the freshly "
            f"computed digest {computed_digest!r} — refusing (tamper/stale "
            "detection)"
        )


def require_template_shape(
    raw: dict[str, Any],
    path: Path,
    *,
    list_keys: tuple[str, ...],
    mapping_keys: tuple[str, ...],
) -> None:
    """Presence/shape-only fidelity check over every template rule-list /"""
    for key in list_keys:
        require_list(raw, key, path, "policy")
    for key in mapping_keys:
        require_mapping_key(raw, key, path)
