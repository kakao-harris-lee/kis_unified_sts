"""tos_runtime.venue.band_source — the declared broker price-band source (CP-3 band 원천"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from decimal import Decimal, DecimalException, InvalidOperation
from typing import Any

from tos.venue import PriceBandTick

__all__ = [
    "BAND_SOURCE_BOUND_TRADING_DATE_KST",
    "BAND_SOURCE_FAILURE_UNKNOWN",
    "BAND_SOURCE_READ_ON_TOKENS",
    "VENUE_BAND_OBSERVED_KIND",
    "BandBounds",
    "BandObservation",
    "BandReader",
    "BandRefusal",
    "BandSourceConfig",
    "band_source_digest",
    "validate_band_values",
]

VENUE_BAND_OBSERVED_KIND = "VENUE_BAND_OBSERVED"

BAND_SOURCE_BOUND_TRADING_DATE_KST = "trading_date_kst"

BAND_SOURCE_FAILURE_UNKNOWN = "unknown"

BAND_SOURCE_READ_ON_TOKENS: frozenset[str] = frozenset({"boot", "phase_change"})


@dataclass(frozen=True)
class BandSourceConfig:
    """What EVERY ``_runtime.band_source`` kind declares, parsed and fail-closed-validated by"""

    kind: str
    instrument: str
    price_scale: int
    bound: str
    read_on: tuple[str, ...]
    failure: str


@dataclass(frozen=True)
class BandObservation:
    """One validated band reading (plan §4.2)."""

    instrument: str
    price_min: int
    price_max: int
    trading_date: str
    raw_payload_digest: str
    source_continuity_id: str
    as_of_ms: int
    basis: int | None
    symmetric_about_basis: bool | None

    @property
    def record_digest(self) -> str:
        """The canonical digest of this observation record — what the venue service binds into"""
        return _canonical_digest(
            {
                "instrument": self.instrument,
                "price_min": self.price_min,
                "price_max": self.price_max,
                "trading_date": self.trading_date,
                "raw_payload_digest": self.raw_payload_digest,
                "source_continuity_id": self.source_continuity_id,
                "basis": self.basis,
                "symmetric_about_basis": self.symmetric_about_basis,
            }
        )


BandReader = Callable[[], BandObservation | None]


@dataclass(frozen=True)
class BandBounds:
    """The scaled, ordered, on-grid band :func:`validate_band_values` produced."""

    price_min: int
    price_max: int
    basis: int | None
    symmetric_about_basis: bool | None


@dataclass(frozen=True)
class BandRefusal:
    """Which clause of :func:`validate_band_values` rejected the values, and with what."""

    reason: str
    detail: str


def _rung_tick(price: int, table: tuple[PriceBandTick, ...]) -> int | None:
    """The tick of the row whose inclusive band covers ``price`` — the same absolute lookup"""
    for row in table:
        if row.band_min <= price <= row.band_max:
            return row.tick
    return None


def validate_band_values(
    *,
    lower_raw: Any,
    upper_raw: Any,
    basis_raw: Any,
    price_scale: int,
    tick_size: int | None,
    lower_label: str,
    upper_label: str,
    price_band_ticks: tuple[PriceBandTick, ...] | None = None,
) -> BandBounds | BandRefusal:
    """Plan §4.2's validation set, in order — the ONE place it exists."""
    lower = _scaled(lower_raw, price_scale)
    upper = _scaled(upper_raw, price_scale)
    if lower is None or upper is None:
        return BandRefusal(
            "non_integral_scale",
            f"{lower_label}={lower_raw!r} {upper_label}={upper_raw!r} "
            f"scale={price_scale}",
        )
    if not 0 < lower < upper:
        return BandRefusal("band_not_ordered", f"min={lower} max={upper}")
    if price_band_ticks:
        ticks = {value: _rung_tick(value, price_band_ticks) for value in (lower, upper)}
        unresolved = [value for value, tick in ticks.items() if tick is None]
        if unresolved:
            return BandRefusal("tick_unresolved", f"no rung covers {unresolved}")
        off_grid = [
            value for value, tick in ticks.items() if tick is not None and value % tick
        ]
        if off_grid:
            return BandRefusal("off_tick_grid", f"price_band_ticks off_grid={off_grid}")
    else:
        if tick_size is None or tick_size <= 0:
            return BandRefusal("tick_size_absent", f"tick_size={tick_size!r}")
        off_grid = [value for value in (lower, upper) if value % tick_size != 0]
        if off_grid:
            return BandRefusal(
                "off_tick_grid", f"tick_size={tick_size} off_grid={off_grid}"
            )
    basis = _scaled(basis_raw, price_scale)
    return BandBounds(
        price_min=lower,
        price_max=upper,
        basis=basis,
        symmetric_about_basis=(
            None if basis is None else (upper - basis) == (basis - lower)
        ),
    )


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    """SHA-256 over a key-sorted, separator-pinned JSON serialization — the same"""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def band_source_digest(config: BandSourceConfig) -> str:
    """The canonical digest of a declared ``band_source`` block — recorded on"""
    payload: dict[str, Any] = {}
    for field in fields(config):
        value = getattr(config, field.name)
        if field.name == "read_on":
            value = sorted(value)
        elif isinstance(value, tuple):
            value = list(value)
        payload[field.name] = value
    return _canonical_digest(payload)


def _scaled(raw: Any, scale: int) -> int | None:
    """``raw × scale`` as an EXACT integer, or ``None``."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        parsed = Decimal(str(raw))
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    if not parsed.is_finite():
        return None
    try:
        value = parsed * scale
    except DecimalException:
        return None
    if value != value.to_integral_value():
        return None
    return int(value)
