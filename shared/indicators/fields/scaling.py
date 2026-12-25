"""Integer scaling for published field values — ONE definition.

The TOS kernel compares only ``bool``/``int``/``str``: a float Critical Input is
dropped at the border (``tos/src/tos/marketfeed/value.py``). So every numeric
field a producer publishes is a scaled integer, and *how* it is rounded is part
of the field's meaning.

These two functions were moved here VERBATIM from
``tools/tos_cp3/produce_fields.py`` (CP-3 B1a) when the declarative field
evaluator needed the same rounding: a second copy is exactly how the legacy-driven
producer and the declarative producer would come to disagree about a bar whose
value lands on a half. ``produce_fields`` re-exports them from this module, so
its published bytes are unchanged — the CP-3 journal rounding is pinned by
``tests/tools/test_cp3_produce_fields.py`` and by the parity test in
``tests/unit/indicators/fields/test_scaling.py``.

The second half of the same question — WHICH integers a venue will accept — is
the ``snap`` of a ``publish`` entry: the venue's price grid is coarser than the
scale, so a scaled price can be an integer the venue has no quote for. The grid
itself is not declared here; the caller hands the evaluator the table its tenant
tree already pins (``_model_view.shape_constraints.price_band_ticks``) under the
name the declaration snaps to, so the ladder keeps ONE canonical copy.

Pure: stdlib ``math`` only.
"""

from __future__ import annotations

import math
from typing import Protocol


def scaled_int_half_up(value: float, scale: int) -> int:
    """Scale a MAGNITUDE by *scale* and round half-up to an ``int``.

    Used for prices and ATR, where the nearest representable value is what is
    wanted and no threshold comparison is made on the published integer.
    Half-up is monotone, so the OHLC relations a ``tos.backtest.Bar`` validates
    (``high >= low``, ``open``/``close`` inside the range) survive the scaling.

    Half-up rather than :func:`round` because ``round`` is banker's rounding,
    whose result depends on the parity of the neighbouring integer —
    deterministic, but not reproducible by a reader who reimplements the scale
    from the sidecar.
    """
    return int(math.floor(value * scale + 0.5))


def scaled_int_toward_zero(value: float, scale: int) -> int:
    """Scale a SIGNED, threshold-compared value and truncate toward zero.

    Used for ``z_x1000``. Two properties half-up does not have:

    * **Symmetric** — ``+1.7995`` and ``-1.7995`` become ``+1799`` and
      ``-1799``, whereas half-up maps them to ``1800`` and ``-1799``.
    * **Conservative at the trigger** — truncation toward zero means
      ``abs(z_x1000) >= scaled_int_toward_zero(extreme_atr_mult, 1000)`` holds
      only when ``abs(z) >= extreme_atr_mult`` really does, so a policy written
      on the integer **never fires where the legacy setup did not**. The price
      is that the published integer understates ``abs(z)`` by up to one unit
      (0.001 ATR); see declared difference D8.
    """
    return int(math.trunc(value * scale))


#: Rounding mode name -> implementation. The ``round:`` key of a ``publish``
#: entry's ``scale`` mapping names one of these; an unknown name is refused by
#: the loader (``schema.py``) rather than silently defaulted, because the two
#: modes disagree on exactly the values a threshold is written against.
ROUNDING_MODES = {
    "half_up": scaled_int_half_up,
    "toward_zero": scaled_int_toward_zero,
}


class PriceGrid(Protocol):
    """A venue's price grid, at the same integer scale a publish entry scales to.

    Satisfied structurally by ``tools/tos_cp3/live_producer/band_line.py
    ::TickLadder``, which reads the tenant tree's ``price_band_ticks`` — this
    layer never reads that file, so the ladder is not copied into a second
    place and ``shared`` does not import ``tools``.
    """

    @property
    def price_scale(self) -> int:
        """The scale the grid's own integers are expressed at."""

    def tick_for(self, scaled_price: int) -> int | None:
        """The grid step covering ``scaled_price``, or ``None`` when off-table."""


def snap_floor(scaled: int, tick: int) -> int:
    """The largest multiple of *tick* at or below *scaled*.

    Floor, not nearest: for a LONG tenant it is the conservative side of a BUY
    and the fillable side of a SELL, and it is monotone, so two prices that
    compare one way before the snap never compare the other way after it.
    """
    return scaled - scaled % tick


#: Snap direction name -> implementation, read from the ``to:`` key of a
#: ``publish`` entry's ``snap`` mapping. Only ``floor`` exists: nearest would
#: move a price UP for a BUY, and the direction is a decision recorded in
#: ``docs/plans/2026-12-16-tos-stock-limit-price-tick-alignment-design.md`` §3.3
#: rather than a free choice of whoever writes the declaration.
SNAP_DIRECTIONS = {"floor": snap_floor}


def walk_ticks(scaled: int, grid: PriceGrid, steps: int) -> int | None:
    """*scaled* moved *steps* rungs along *grid*, or ``None`` when off-table.

    Negative *steps* walk down, positive up. One rung is not a constant: the
    grid's step changes with the price band, so ``scaled + steps * tick`` is the
    wrong price for any walk that crosses a boundary. Each rung asks the grid
    again — downward from the price just BELOW the current one, because a
    boundary price belongs to the band above it, so the rung leaving it is the
    coarser band's step only when the walk goes up.

    Used for the ``offset_ticks`` of a ``snap``, whose reason for existing is in
    ``docs/plans/2026-12-25-tos-exit-limit-adverse-ticks-design.md`` §3.2.
    """
    price = scaled
    for _ in range(abs(steps)):
        tick = grid.tick_for(price - 1 if steps < 0 else price)
        if tick is None:
            return None
        price = price - tick if steps < 0 else price + tick
    # SAFETY: a walk that ARRIVES off-table publishes no value — the rung above the
    # ladder's top row is a price the venue has no quote for, and offering the
    # last in-table price instead would send an order at a price nobody declared
    if grid.tick_for(price) is None:
        return None
    return price


#: The grid name a ``publish`` entry may snap to: the tenant tree's own venue
#: constraint policy ladder. A name is used rather than the table itself so the
#: declaration says WHICH grid without becoming a second copy of it.
VENUE_TICK_LADDER = "venue_tick_ladder"

#: Every grid name a declaration may reference. Checked at load, like
#: :data:`ROUNDING_MODES`, so a typo refuses the declaration instead of
#: surfacing later as a table the caller did not hand over.
GRID_NAMES = frozenset({VENUE_TICK_LADDER})


__all__ = [
    "GRID_NAMES",
    "ROUNDING_MODES",
    "SNAP_DIRECTIONS",
    "VENUE_TICK_LADDER",
    "PriceGrid",
    "scaled_int_half_up",
    "scaled_int_toward_zero",
    "snap_floor",
    "walk_ticks",
]
