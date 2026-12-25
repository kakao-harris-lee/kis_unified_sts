"""Unit + golden tests for ``shared.risk.primitives.stops``."""

from __future__ import annotations

import pytest

from shared.models.position import PositionSide
from shared.risk.primitives.stops import atr_stop_level, pct_trailing_stop_level

SIDES = [PositionSide.LONG, PositionSide.SHORT]


class TestAtrStopLevel:
    """atr_stop_level unit + golden."""

    def test_long_level_below_reference(self) -> None:
        assert atr_stop_level(100.0, 2.0, 1.5, PositionSide.LONG) == 97.0

    def test_short_level_above_reference(self) -> None:
        assert atr_stop_level(100.0, 2.0, 1.5, PositionSide.SHORT) == 103.0

    @pytest.mark.parametrize("atr", [0.5, 2.0, 35.0])
    @pytest.mark.parametrize("mult", [1.0, 2.5, 3.0])
    def test_long_short_mirror_symmetry(self, atr: float, mult: float) -> None:
        ref = 250.5
        long_level = atr_stop_level(ref, atr, mult, PositionSide.LONG)
        short_level = atr_stop_level(ref, atr, mult, PositionSide.SHORT)
        assert ref - long_level == pytest.approx(short_level - ref)

    @pytest.mark.parametrize("side", SIDES)
    @pytest.mark.parametrize("extreme", [95.0, 100.0, 351.25])
    @pytest.mark.parametrize("atr", [0.4, 2.0, 12.5])
    @pytest.mark.parametrize("mult", [1.0, 2.0, 3.5])
    def test_grid_golden(
        self, side: PositionSide, extreme: float, atr: float, mult: float
    ) -> None:
        """LONG: ``extreme - mult*atr`` ; SHORT: ``extreme + mult*atr``."""
        offset = mult * atr
        expected = extreme - offset if side == PositionSide.LONG else extreme + offset
        assert atr_stop_level(extreme, atr, mult, side) == expected

    @pytest.mark.parametrize("highest_high", [100.0, 351.25, 70000.0])
    @pytest.mark.parametrize("atr", [0.4, 2.0, 350.0])
    @pytest.mark.parametrize("mult", [2.0, 3.0])
    def test_chandelier_level_golden(
        self, highest_high: float, atr: float, mult: float
    ) -> None:
        """chandelier_stop = highest_high - atr * multiplier (LONG-shaped)."""
        assert atr_stop_level(highest_high, atr, mult, PositionSide.LONG) == (
            highest_high - atr * mult
        )


class TestPctTrailingStopLevel:
    """pct_trailing_stop_level unit + golden."""

    def test_long_level(self) -> None:
        assert pct_trailing_stop_level(110.0, 0.03, PositionSide.LONG) == pytest.approx(
            106.7
        )

    def test_short_level(self) -> None:
        assert pct_trailing_stop_level(90.0, 0.03, PositionSide.SHORT) == pytest.approx(
            92.7
        )

    @pytest.mark.parametrize("retrace", [-0.03, 0.03])
    def test_sign_of_retrace_ignored(self, retrace: float) -> None:
        """Legacy sites configure negative gaps and abs() them."""
        assert pct_trailing_stop_level(
            110.0, retrace, PositionSide.LONG
        ) == pytest.approx(106.7)

    @pytest.mark.parametrize("extreme", [104.0, 110.0, 351.25])
    @pytest.mark.parametrize("gap", [-0.05, -0.03, -0.015])
    @pytest.mark.parametrize("side", SIDES)
    def test_grid_golden(self, extreme: float, gap: float, side: PositionSide) -> None:
        """LONG: ``extreme*(1-|gap|)`` ; SHORT: ``extreme*(1+|gap|)``."""
        g = abs(gap)
        if side == PositionSide.LONG:
            expected = extreme * (1 - g)
        else:
            expected = extreme * (1 + g)
        assert pct_trailing_stop_level(extreme, gap, side) == pytest.approx(expected)

    @pytest.mark.parametrize(
        ("side", "extreme", "expected"),
        [
            (PositionSide.LONG, 110.0, 108.35),
            (PositionSide.SHORT, 90.0, 91.35),
        ],
    )
    def test_overshoot_gap_level_golden(
        self, side: PositionSide, extreme: float, expected: float
    ) -> None:
        """Primitive level for the tightened overshoot gap (0.015)."""
        assert pct_trailing_stop_level(extreme, -0.015, side) == pytest.approx(expected)
