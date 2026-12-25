"""Stateless stop-level primitives (P4-a).

Pure level calculations for the stop shapes exit generators used to compute
inline.

Statelessness contract:
    The high-water-mark / favorable extreme is passed IN as an argument. Its
    canonical source is the ``Position`` price tracking (see
    ``shared.risk.primitives.extremes``).

No hardcoded thresholds; every multiplier/percentage is a parameter.
"""

from __future__ import annotations

from shared.models.position import PositionSide

__all__ = [
    "atr_stop_level",
    "pct_trailing_stop_level",
]


def atr_stop_level(
    reference_price: float,
    atr: float,
    multiplier: float,
    side: PositionSide,
) -> float:
    """ATR-offset stop level on the adverse side of a reference price.

    LONG: ``reference - multiplier * atr``; SHORT: ``reference + multiplier *
    atr``. With ``reference_price`` == favorable extreme this is the trailing /
    chandelier level; with ``reference_price`` == entry price it is the
    catastrophic-backstop level.

    Args:
        reference_price: Anchor price (favorable extreme or entry price).
        atr: ATR in absolute price units (see
            ``shared.risk.primitives.atr_read.normalize_atr``).
        multiplier: ATR multiple for the stop distance.
        side: Position direction.

    Returns:
        Stop level in price units.
    """
    offset = multiplier * atr
    if side == PositionSide.SHORT:
        return reference_price + offset
    return reference_price - offset


def pct_trailing_stop_level(
    extreme: float, retrace_pct: float, side: PositionSide
) -> float:
    """Percent-retrace trailing stop level from the favorable extreme.

    LONG: ``extreme * (1 - |retrace_pct|)``; SHORT: ``extreme * (1 +
    |retrace_pct|)``. The ``abs()`` mirrors the legacy sites, which take
    ``abs()`` of the configured gap before applying it.

    Args:
        extreme: Favorable extreme since entry (high for LONG, low for SHORT).
        retrace_pct: Allowed retrace as a ratio (``0.01`` == 1%); sign is
            ignored.
        side: Position direction.

    Returns:
        Trailing stop level in price units.
    """
    gap = abs(retrace_pct)
    if side == PositionSide.SHORT:
        return extreme * (1 + gap)
    return extreme * (1 - gap)
