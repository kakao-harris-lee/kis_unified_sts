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


#: The KRX 호가가격단위 ladder the shipped stock tree pins, at scale 100
#: (``config/tos_runtime/cp3-setup-d-stock-005930/venue_constraint_policy.yaml``
#: ``::_model_view.shape_constraints.price_band_ticks``). A published market
#: rule, not market data, so it is a committed fixture.
_KRX_ROWS: tuple[tuple[int, int, int], ...] = (
    (100, 199_999, 100),
    (200_000, 499_999, 500),
    (500_000, 1_999_999, 1_000),
    (2_000_000, 4_999_999, 5_000),
    (5_000_000, 19_999_999, 10_000),
    (20_000_000, 49_999_999, 50_000),
    (50_000_000, 999_999_999, 100_000),
)


@dataclass(frozen=True)
class _Ladder:
    """A caller's price grid: the KRX rungs, or the lowest two of them."""

    price_scale: int = 100
    rows: tuple[tuple[int, int, int], ...] = _KRX_ROWS[:2]

    def tick_for(self, scaled_price: int) -> int | None:
        for band_min, band_max, tick in self.rows:
            if band_min <= scaled_price <= band_max:
                return tick
        return None


def _published(
    close: float, publish: list[dict[str, Any]] | None = None, **kwargs: Any
) -> dict[str, Any]:
    """The published record of one bar, with a ladder supplied."""
    evaluator = FieldEvaluator(
        parsed([_CLOSE], publish if publish is not None else _PUBLISH),
        grids={VENUE_TICK_LADDER: _Ladder(**kwargs)},
    )
    return dict(evaluator.step(bar(close=close)).published)


def _walked(offset_ticks: int) -> list[dict[str, Any]]:
    """A single publish entry that snaps and then walks *offset_ticks* rungs."""
    return [
        {
            "field": "close",
            "as": "walked_x100",
            "scale": {"mult": 100, "round": "half_up"},
            "snap": {
                "grid": VENUE_TICK_LADDER,
                "to": "floor",
                "offset_ticks": offset_ticks,
            },
        }
    ]


def test_a_price_off_the_grid_floors_to_its_rung() -> None:
    """1,500.50원 on the 1원 rung — the half-rung remainder is dropped, not rounded up."""
    assert _published(1500.50) == {"close_x100": 150_050, "close_tick_x100": 150_000}


def test_a_price_on_the_grid_is_unchanged() -> None:
    assert _published(1500.0) == {"close_x100": 150_000, "close_tick_x100": 150_000}


def test_a_price_at_a_rung_boundary_uses_the_rung_it_sits_in() -> None:
    """1,999.99원 is still the 1원 rung, so it keeps its 99 jeon — the 5원 rung above"""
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


@pytest.mark.parametrize(
    ("close", "offset_ticks", "expected"),
    [
        (1500.0, -5, 149_500),
        (2000.0, -5, 199_500),
        (1999.99, 5, 202_000),
        (50_000.0, -5, 4_975_000),
    ],
    ids=["inside-one-band", "down-across-a-boundary", "up-across", "down-across-high"],
)
def test_the_walk_asks_the_ladder_again_at_every_rung(
    close: float, offset_ticks: int, expected: int
) -> None:
    """A rung is the band's step, so a walk that crosses a boundary changes step.

    2,000.00원 five rungs down is 1,999.50원 (the 1원 band), not the 1,975.00원
    that five 5원 rungs would give.
    """
    assert _published(close, _walked(offset_ticks), rows=_KRX_ROWS) == {
        "walked_x100": expected
    }


@pytest.mark.parametrize(
    ("close", "offset_ticks"),
    [(1.0, -1), (9_999_000.0, 1)],
    ids=["departure-below-the-table", "arrival-above-the-table"],
)
def test_a_walk_off_the_table_publishes_no_value(
    close: float, offset_ticks: int
) -> None:
    """Fail-closed, as an off-table snap is: the key is absent, not clamped."""
    assert _published(close, _walked(offset_ticks), rows=_KRX_ROWS) == {}
