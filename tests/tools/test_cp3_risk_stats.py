"""일별 손익 낙폭 통계와 불리한 가격 차이의 순수 계산 검증."""

from __future__ import annotations

import random
from collections.abc import Sequence
from decimal import Decimal
from itertools import groupby

import pytest

from tools.tos_cp3.risk_stats import adverse_diff, drawdown_stats

D = Decimal
UNKNOWN = {"mdd": None, "worst_day": None, "max_loss_streak": None}


def test_mixed_daily_pnl_matches_hand_calculated_drawdown_and_streak() -> None:
    stats = drawdown_stats([D(10), D(-4), D(-6), D(8), D(-3)])

    assert stats == {"mdd": D(10), "worst_day": D(-6), "max_loss_streak": 2}


@pytest.mark.parametrize(
    "daily_pnl",
    [[], [D(3), None, D(-2)], [None]],
    ids=["empty", "unknown-day", "only-unknown"],
)
def test_empty_or_unknown_daily_pnl_has_no_stats(
    daily_pnl: Sequence[Decimal | None],
) -> None:
    assert drawdown_stats(daily_pnl) == UNKNOWN


def test_all_profitable_days_have_zero_drawdown_and_loss_streak() -> None:
    assert drawdown_stats([D(3), D(1), D(2)]) == {
        "mdd": D(0),
        "worst_day": D(1),
        "max_loss_streak": 0,
    }


def test_initial_zero_is_a_peak_candidate() -> None:
    stats = drawdown_stats([D(-5), D(2), D(-1)])

    assert stats["mdd"] == D(5)


def test_zero_pnl_breaks_a_loss_streak() -> None:
    stats = drawdown_stats([D(-1), D(0), D(-2), D(-3), D(0), D(-4)])

    assert stats["max_loss_streak"] == 2


@pytest.mark.parametrize(
    ("side", "reference", "price", "expected"),
    [
        ("BUY", D(100), D(102), (D(2), D(200))),
        ("SELL", D(100), D(98), (D(2), D(200))),
        ("BUY", D(100), D(100), (D(0), D(0))),
        ("SELL", D(100), D(100), (D(0), D(0))),
        ("BUY", D(100), D(98), (D(-2), D(-200))),
        ("SELL", D(100), D(102), (D(-2), D(-200))),
    ],
)
def test_adverse_diff_sign_follows_side(
    side: str,
    reference: Decimal,
    price: Decimal,
    expected: tuple[Decimal, Decimal],
) -> None:
    assert adverse_diff(side, reference, price) == expected


def test_adverse_diff_does_not_round_repeating_basis_points() -> None:
    difference, basis_points = adverse_diff("BUY", D(3), D("3.01"))

    assert difference == D("0.01")
    assert basis_points == D("0.01") / D(3) * D(10_000)


@pytest.mark.parametrize("reference", [D(0), D(-1)])
def test_adverse_diff_rejects_nonpositive_reference(reference: Decimal) -> None:
    with pytest.raises(ValueError):
        adverse_diff("BUY", reference, D(1))


@pytest.mark.parametrize("side", ["HOLD", "buy", ""])
def test_adverse_diff_rejects_unknown_side(side: str) -> None:
    with pytest.raises(ValueError):
        adverse_diff(side, D(100), D(100))


def reference_drawdown_stats(
    daily_pnl: Sequence[Decimal | None],
) -> dict[str, Decimal | int | None]:
    values = [pnl for pnl in daily_pnl if pnl is not None]
    if not values or len(values) != len(daily_pnl):
        return UNKNOWN

    cumulative = [D(0)]
    for pnl in values:
        cumulative.append(cumulative[-1] + pnl)
    drawdowns = [
        max(cumulative[: index + 1]) - current
        for index, current in enumerate(cumulative)
    ]
    streaks = [
        len(list(group))
        for is_loss, group in groupby(values, key=lambda pnl: pnl < 0)
        if is_loss
    ]
    return {
        "mdd": max(drawdowns),
        "worst_day": min(values),
        "max_loss_streak": max(streaks, default=0),
    }


def test_seeded_synthetic_columns_match_simple_reference_implementation() -> None:
    rng = random.Random(73021)

    for length in range(25):
        for _ in range(10):
            daily_pnl = [
                None if rng.randrange(17) == 0 else D(rng.randint(-20, 20))
                for _ in range(length)
            ]
            assert drawdown_stats(daily_pnl) == reference_drawdown_stats(daily_pnl)
