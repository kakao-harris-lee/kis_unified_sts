"""Trustworthy Time runtime config loader (slice plan §1 item 4)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from tos_runtime.venue._policy_primitives import (
    FilledStrNonBlank,
    NonNegativeInt,
    PolicyDocumentModel,
    PositiveInt,
    render_validation_error,
)

__all__ = ["TimeConfigError", "TrustworthyTimeConfig", "load_time_config"]


class TimeConfigError(Exception):
    """Raised when the Trustworthy Time config is missing, malformed, or"""


@dataclass(frozen=True)
class TrustworthyTimeConfig:
    """Fully-valued Trustworthy Time runtime configuration."""

    max_time_source_precision_ms: int
    max_time_transport_and_queue_uncertainty_ms: int
    max_time_conservative_freshness_age_ms: int
    max_future_timestamp_tolerance_ms: int
    max_process_suspension_ms: int
    max_time_source_disagreement_ms: int
    min_time_independent_reference_count: int
    max_clock_domain_conversion_uncertainty_ms: int
    max_send_result_wait_ms: int
    max_critical_input_consumer_receipt_age_ms: int
    max_time_source_sequence_gap_ms: int
    tz_db_version: str
    trading_calendar_version: str
    verification_profile_version: str
    safety_profile_version: str
    time_health_snapshot_heartbeat_ms: int


class TrustworthyTimeDocument(PolicyDocumentModel):
    """``time.yaml`` — the Bounds-Approver bounds, the pinned versions, and one heartbeat."""

    max_time_source_precision_ms: NonNegativeInt = Field(
        alias="MAX_time_source_precision_ms"
    )
    max_time_transport_and_queue_uncertainty_ms: NonNegativeInt = Field(
        alias="MAX_time_transport_and_queue_uncertainty_ms"
    )
    max_time_conservative_freshness_age_ms: NonNegativeInt = Field(
        alias="MAX_time_conservative_freshness_age_ms"
    )
    max_future_timestamp_tolerance_ms: NonNegativeInt = Field(
        alias="MAX_future_timestamp_tolerance_ms"
    )
    max_process_suspension_ms: NonNegativeInt = Field(alias="MAX_process_suspension_ms")
    max_time_source_disagreement_ms: NonNegativeInt = Field(
        alias="MAX_time_source_disagreement_ms"
    )
    min_time_independent_reference_count: NonNegativeInt = Field(
        alias="MIN_time_independent_reference_count"
    )
    max_clock_domain_conversion_uncertainty_ms: NonNegativeInt = Field(
        alias="MAX_clock_domain_conversion_uncertainty_ms"
    )
    # SAFETY: a zero wait bound is not a shorter wait, it is a silently-disabled send boundary (independent review finding #16) — hence strictly positive where the other bounds admit zero
    max_send_result_wait_ms: PositiveInt = Field(alias="MAX_send_result_wait_ms")
    max_critical_input_consumer_receipt_age_ms: NonNegativeInt = Field(
        alias="MAX_critical_input_consumer_receipt_age_ms"
    )
    max_time_source_sequence_gap_ms: NonNegativeInt = Field(
        alias="MAX_time_source_sequence_gap_ms"
    )
    tz_db_version: FilledStrNonBlank
    trading_calendar_version: FilledStrNonBlank
    verification_profile_version: FilledStrNonBlank
    safety_profile_version: FilledStrNonBlank
    time_health_snapshot_heartbeat_ms: PositiveInt


_BOUND_FIELD_BY_KEY: dict[str, str] = {
    field.alias: name
    for name, field in TrustworthyTimeDocument.model_fields.items()
    if field.alias is not None
}


def load_time_config(path: Path) -> TrustworthyTimeConfig:
    """Load + validate a Trustworthy Time config file, fail-closed."""
    if not path.is_file():
        raise TimeConfigError(f"time config file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TimeConfigError(f"time config file could not be read: {path}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise TimeConfigError(f"time config file is not valid YAML: {path}") from exc
    if not isinstance(raw, dict):
        raise TimeConfigError(
            f"time config file must be a top-level mapping: {path} (got {type(raw)!r})"
        )
    try:
        document = TrustworthyTimeDocument.model_validate(raw)
    except ValidationError as exc:
        raise TimeConfigError(
            render_validation_error(exc, path, "time config")
        ) from exc
    return TrustworthyTimeConfig(
        max_time_source_precision_ms=document.max_time_source_precision_ms,
        max_time_transport_and_queue_uncertainty_ms=(
            document.max_time_transport_and_queue_uncertainty_ms
        ),
        max_time_conservative_freshness_age_ms=(
            document.max_time_conservative_freshness_age_ms
        ),
        max_future_timestamp_tolerance_ms=document.max_future_timestamp_tolerance_ms,
        max_process_suspension_ms=document.max_process_suspension_ms,
        max_time_source_disagreement_ms=document.max_time_source_disagreement_ms,
        min_time_independent_reference_count=(
            document.min_time_independent_reference_count
        ),
        max_clock_domain_conversion_uncertainty_ms=(
            document.max_clock_domain_conversion_uncertainty_ms
        ),
        max_send_result_wait_ms=document.max_send_result_wait_ms,
        max_critical_input_consumer_receipt_age_ms=(
            document.max_critical_input_consumer_receipt_age_ms
        ),
        max_time_source_sequence_gap_ms=document.max_time_source_sequence_gap_ms,
        tz_db_version=document.tz_db_version,
        trading_calendar_version=document.trading_calendar_version,
        verification_profile_version=document.verification_profile_version,
        safety_profile_version=document.safety_profile_version,
        time_health_snapshot_heartbeat_ms=document.time_health_snapshot_heartbeat_ms,
    )
