"""``publish: snap`` — a scaled price put on the venue's own grid."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from shared.indicators.fields import (
    VENUE_TICK_LADDER,
    FieldEvaluator,
    FieldSpecError,
)

from .conftest import bar, parsed

_CLOSE: dict[str, Any] = {"name": "close", "op": "bar.close"}

_PUBLISH: list[dict[str, Any]] = [
    {"field": "close", "as": "close_x100", "scale": {"mult": 100, "round": "half_up"}},
    {
        "field": "close",
        "as": "close_tick_x100",
        "scale": {"mult": 100, "round": "half_up"},
        "snap": {"grid": VENUE_TICK_LADDER, "to": "floor"},
    },
]


@dataclass(frozen=True)
class _Ladder:
    """A caller's price grid: two synthetic rungs at ``price_scale``."""

    price_scale: int = 100

    def tick_for(self, scaled_price: int) -> int | None:
        if 100 <= scaled_price <= 199_999:
            return 100
        if 200_000 <= scaled_price <= 499_999:
            return 500
        return None


def _published(close: float, **kwargs: Any) -> dict[str, Any]:
    """The published record of one bar, with the two-rung ladder supplied."""
    evaluator = FieldEvaluator(
        parsed([_CLOSE], _PUBLISH), grids={VENUE_TICK_LADDER: _Ladder(**kwargs)}
    )
    return dict(evaluator.step(bar(close=close)).published)


def test_a_price_off_the_grid_floors_to_its_rung() -> None:
    """1,500.50원 on the 1원 rung — the half-rung remainder is dropped, not rounded up."""
    assert _published(1500.50) == {"close_x100": 150_050, "close_tick_x100": 150_000}


def test_a_price_on_the_grid_is_unchanged() -> None:
    assert _published(1500.0) == {"close_x100": 150_000, "close_tick_x100": 150_000}


def test_a_price_at_a_rung_boundary_uses_the_rung_it_sits_in() -> None:
    """1,999.99원 is still the 1원 rung, so it keeps its 99 jeon — the 5원 rung above

    it would have floored the same price to 1,995원.
    """
    assert _published(1999.99) == {"close_x100": 199_999, "close_tick_x100": 199_900}


def test_a_price_outside_the_table_publishes_no_value_for_the_snapped_name() -> None:
    """Fail-closed: the key is absent, not the nearest in-table price."""
    assert _published(5000.0) == {"close_x100": 500_000}


def test_a_declaration_that_snaps_without_its_table_does_not_start() -> None:
    with pytest.raises(FieldSpecError, match="was not given"):
        FieldEvaluator(parsed([_CLOSE], _PUBLISH))


def test_a_table_at_another_scale_than_the_publish_entry_does_not_start() -> None:
    with pytest.raises(FieldSpecError, match="expressed at scale 1000"):
        FieldEvaluator(
            parsed([_CLOSE], _PUBLISH),
            grids={VENUE_TICK_LADDER: _Ladder(price_scale=1000)},
        )
