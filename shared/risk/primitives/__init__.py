"""Risk primitives library (P4-a): pure, stateless extreme / stop / ATR math.

Single source for the side-aware risk math copy-pasted across exit
generators. Landed as a zero-consumer library (P4-a); the exit generators it
was meant to serve were deleted before the rewiring happened.

Modules:
    extremes: Favorable extreme since entry (``_get_extreme_since_entry``
        unification, ``Position``-sourced).
    stops: Stateless stop-level calculations (HWM passed in).
    atr_read: Normalized-ATR re-expression (calculation SoT stays in the
        P1 indicator engine).
    breakers: Loss-breaker threshold predicates (P4-d) — shared
        loss-fraction / consecutive-count math for the kill-switch conditions
        and the MDD/consecutive filters. Shares the predicate only; each
        consumer keeps its own thresholds, actions, and boundary semantics.
"""

from shared.risk.primitives.atr_read import normalize_atr
from shared.risk.primitives.breakers import consecutive_exceeds, loss_fraction_exceeds
from shared.risk.primitives.extremes import extreme_since_entry
from shared.risk.primitives.stops import atr_stop_level, pct_trailing_stop_level

__all__ = [
    "atr_stop_level",
    "consecutive_exceeds",
    "extreme_since_entry",
    "loss_fraction_exceeds",
    "normalize_atr",
    "pct_trailing_stop_level",
]
